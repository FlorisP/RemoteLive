package nl.florisp.remotelive

import android.app.*
import android.app.job.*
import android.content.*
import android.content.pm.*
import android.net.*
import android.os.Build
import androidx.core.content.FileProvider
import org.json.JSONArray
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import java.security.MessageDigest
import java.util.concurrent.Executors

internal const val signer = "1dec4df79deb29b1fb28945a8c677a636229aa1fbc0f606a26c65439a70b3859"
internal val downloads = Executors.newSingleThreadExecutor()

private fun ByteArray.hex() = joinToString("") { "%02x".format(it) }
@Suppress("DEPRECATION")
private fun PackageInfo.code() = if (Build.VERSION.SDK_INT >= 28) longVersionCode else versionCode.toLong()
// Bind each approved app ID to its release certificate without publishing the private catalog.
private val appPins = setOf(
    "36985107b32401914e3ab05aaa6e85557a5d83b9d119b84557c138e69a6e3183", // RemoteLive
    "e3e60e04de5930fa74a5cf45a4e942a865d20d3f9294140b0dbe7f88a2a5c457",
    "67f5ba1a2331e9946ac092e5163de9911057611488e75786a1812152a53d2fa3",
    "b8306d59f568865dc8a0e7336aeb3a3860d8fc4b9fb8eacc3da1359cc27a8ed7",
    "2f363549f47bb77d79b73b9bd3384bac69b563ceb55d91413b72f1bfbcb84873",
    "49cff87c59e248e88ea09bafc6ddc4578da8cf90de8be437dac7649b146ba8d0",
    "0bc26a31dfd6fa508a2bd9fcdeb67888fe30959227998a947cfc8287864edbd7",
    "85129c9f82381e0ce072f22ca8e0735c5c212ec761efd00f91747acb3126ffc3",
)
@Suppress("DEPRECATION")
private fun PackageInfo.trusted() = signatures?.singleOrNull()?.let {
    val sha = MessageDigest.getInstance("SHA-256")
    val cert = sha.digest(it.toByteArray()).hex()
    if (packageName.startsWith("com.tanoshimobile.") || packageName == "com.TanoshiMobile.Wordfitt") cert == signer
    else sha.digest("$packageName:$cert".toByteArray()).hex() in appPins
} == true

data class GameBuild(val id: String, val name: String, val version: Long, val hash: String, val size: Long)

class Updates(private val ctx: Context) {
    private val prefs = ctx.getSharedPreferences("updates", Context.MODE_PRIVATE)
    private val pm = ctx.packageManager
    private val installer = pm.packageInstaller
    private val jobs = ctx.getSystemService(JobScheduler::class.java)
    private val base get() = prefs.getString("base", null) ?: error("Geen server")
    val enabled get() = prefs.getBoolean("auto", false)
    val allowed get() = Build.VERSION.SDK_INT < 26 || pm.canRequestPackageInstalls()

    fun server(url: String) {
        prefs.edit().putString("base",url).apply()
    }

    fun schedule(on: Boolean) {
        if (on) {
            val job = JobInfo.Builder(71,ComponentName(ctx, UpdateJob::class.java))
                .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)
                .setPersisted(true).setPeriodic(15 * 60_000L).build()
            check(jobs.schedule(job) == JobScheduler.RESULT_SUCCESS)
        } else jobs.cancel(71)
        prefs.edit().putBoolean("auto",on).apply()
    }

    private fun <T> read(path: String, block: (java.io.InputStream) -> T): T {
        val cm = ctx.getSystemService(ConnectivityManager::class.java)
        val network = cm.activeNetwork ?: error("Geen netwerk")
        check(cm.getNetworkCapabilities(network)?.hasTransport(NetworkCapabilities.TRANSPORT_VPN)==true)
        val conn = network.openConnection(URL(base + path)) as HttpURLConnection
        conn.setRequestProperty("X-RemoteLive-App","2")
        conn.instanceFollowRedirects=false
        conn.connectTimeout=6000
        conn.readTimeout=30000
        conn.useCaches=false
        return try {
            check(conn.responseCode == 200)
            conn.inputStream.use(block)
        } finally { conn.disconnect() }
    }

    private fun catalog(): List<GameBuild> {
        val raw=read("/updates") { input ->
            val bytes=ByteArray(65536)
            var n=0
            while(n<bytes.size){
                val count=input.read(bytes,n,bytes.size-n)
                if(count<0)break
                n+=count
            }
            require(n<bytes.size)
            String(bytes,0,n,Charsets.UTF_8)
        }
        val list=JSONArray(raw)
        require(list.length()<=100)
        return (0 until list.length()).map {
            val obj=list.getJSONObject(it)
            GameBuild(obj.getString("id"),obj.getString("name"),obj.getLong("version"),
                obj.getString("hash"),obj.getLong("size")).also { b ->
                require(b.id.matches(Regex("[a-zA-Z][a-zA-Z0-9_]*([.][a-zA-Z][a-zA-Z0-9_]*)+")) &&
                    b.hash.matches(Regex("[a-f0-9]{64}")) && b.size in 1..1_073_741_824L && b.version>0)
            }
        }
    }

    @Suppress("DEPRECATION")
    private fun installed(b: GameBuild) = try {
        pm.getPackageInfo(b.id,PackageManager.GET_SIGNATURES)
    } catch (_: PackageManager.NameNotFoundException) { null }

    fun list(): List<Map<String,Any>> = catalog().map { b ->
        val old=installed(b)
        val message = prefs.getString(b.id,"") ?: ""
        val changed = prefs.getLong("version."+b.id,0L) != b.version
        val stale = message in listOf("Downloaden…","Installeren…") &&
            System.currentTimeMillis()-prefs.getLong("time."+b.id,0L) > 600000
        mapOf("id" to b.id,"name" to b.name,"version" to b.version,"size" to b.size,"hash" to b.hash,
            "old" to (old?.code() ?: 0L),"compatible" to (old?.trusted() != false),
            "message" to (if(changed || stale) "" else message))
    }

    fun run(target: String) {
        val auto = target=="auto"
        if (!allowed || (auto && !enabled)) return
        // Replacing our own APK can stop this process.
        for (b in catalog().sortedBy { it.id == ctx.packageName }) {
            if (b.id == ctx.packageName && MainActivity.playing) continue
            if (target!="all" && !auto && b.id!=target) continue
            val old=installed(b)
            if (old==null && target!=b.id) continue
            if (old!=null && (!old.trusted() || old.code()>=b.version)) continue
            if (auto && (!enabled || Thread.currentThread().isInterrupted)) return
            val sessions=installer.mySessions.filter { it.appPackageName==b.id }
            if (sessions.isNotEmpty()) {
                val stale = System.currentTimeMillis()-prefs.getLong("time."+b.id,0L) > 600000
                if (auto || (!stale && prefs.getString(b.id,"")!="Bevestiging nodig")) continue
                sessions.forEach { runCatching { installer.abandonSession(it.sessionId) } }
            }
            if (auto && prefs.getLong("defer."+b.id,0L)==b.version) continue
            prefs.edit().putLong("version."+b.id,b.version).putLong("time."+b.id,System.currentTimeMillis()).apply()
            message(b.id,"Downloaden…")
            try { install(b,auto,target==b.id) } catch (_:Exception) { message(b.id,"Update mislukt. Probeer opnieuw.") }
        }
    }

    private fun message(id:String,text:String) = prefs.edit().putString(id,text).apply()

    @Suppress("DEPRECATION")
    private fun downloadVerified(b:GameBuild,file:File) {
        val digest=MessageDigest.getInstance("SHA-256")
        read("/updates/"+b.hash) { input ->
            file.outputStream().use { out ->
                val buf=ByteArray(65536)
                var written=0L
                while(true){
                    val n=input.read(buf)
                    if(n<0)break
                    written+=n
                    check(written<=b.size && !Thread.currentThread().isInterrupted)
                    digest.update(buf,0,n)
                    out.write(buf,0,n)
                }
                check(written==b.size && digest.digest().hex()==b.hash)
            }
        }
        val info=pm.getPackageArchiveInfo(file.path,PackageManager.GET_SIGNATURES) ?: error("APK")
        check(info.packageName==b.id && info.code()==b.version && info.trusted())
    }

    fun prepareShare(id:String,hash:String):Uri {
        // Only serve the exact catalog entry the user tapped, even after a refresh.
        val b=catalog().single { it.id==id && it.hash==hash }
        check(installed(b)?.trusted()!=false)
        val root=File(ctx.cacheDir,"shared-apks")
        check(root.isDirectory || root.mkdirs())
        val cutoff=System.currentTimeMillis()-24*60*60_000L
        root.listFiles()?.filter { it.lastModified()<cutoff }?.forEach { it.deleteRecursively() }
        val dir=File(root,java.util.UUID.randomUUID().toString())
        check(dir.mkdir())
        val name=b.name.replace(Regex("[^A-Za-z0-9_-]+"),"-").trim('-').take(80).ifEmpty { "App" }
        val file=File(dir,"$name.apk")
        try {
            downloadVerified(b,file)
            return FileProvider.getUriForFile(ctx,ctx.packageName+".sharedapk",file)
        } catch(e:Exception) {
            dir.deleteRecursively()
            throw e
        }
    }

    private fun install(b:GameBuild,auto:Boolean,explicit:Boolean) {
        val file=File(ctx.cacheDir,"update.apk")
        try {
            downloadVerified(b,file)
            val current=installed(b)
            if((auto && !enabled) || (current==null && !explicit))return
            if(current!=null && (!current.trusted() || current.code()>=b.version))return
            val params=PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL)
            params.setAppPackageName(b.id)
            params.setSize(b.size)
            if(Build.VERSION.SDK_INT>=31 && current!=null)
                params.setRequireUserAction(PackageInstaller.SessionParams.USER_ACTION_NOT_REQUIRED)
            val id=installer.createSession(params)
            try {
                installer.openSession(id).use { session ->
                    session.openWrite("base.apk",0,b.size).use { out ->
                        file.inputStream().use { it.copyTo(out) }
                        session.fsync(out)
                    }
                    val result=Intent(ctx,InstallResult::class.java).putExtra("game",b.id)
                        .putExtra("version",b.version).putExtra("session",id)
                    val flags=PendingIntent.FLAG_UPDATE_CURRENT or
                        (if(Build.VERSION.SDK_INT>=31) PendingIntent.FLAG_MUTABLE else 0)
                    if (b.id == ctx.packageName && MainActivity.playing) {
                        installer.abandonSession(id)
                        message(b.id,"")
                        return
                    }
                    message(b.id,"Installeren…")
                    session.commit(PendingIntent.getBroadcast(ctx,id,result,flags).intentSender)
                }
            } catch(e:Exception){ installer.abandonSession(id); throw e }
        } finally { file.delete() }
    }
}

class UpdateJob:JobService(){
    private var task:java.util.concurrent.Future<*>?=null
    override fun onStartJob(params:JobParameters):Boolean {
        task=downloads.submit {
            val failed=runCatching { Updates(applicationContext).run("auto") }.isFailure
            if(!Thread.currentThread().isInterrupted)jobFinished(params,failed)
        }
        return true
    }
    override fun onStopJob(params:JobParameters):Boolean { task?.cancel(true); return true }
}

class InstallResult:BroadcastReceiver(){
    override fun onReceive(context:Context,intent:Intent){
        val id=intent.getStringExtra("game")?:return
        val prefs=context.getSharedPreferences("updates",Context.MODE_PRIVATE)
        val version=intent.getLongExtra("version",0L)
        val manager=context.getSystemService(NotificationManager::class.java)
        val status=intent.getIntExtra(PackageInstaller.EXTRA_STATUS,-2)
        manager.cancel(id.hashCode())
        if(status==PackageInstaller.STATUS_PENDING_USER_ACTION){
            prefs.edit().putString(id,"Bevestiging nodig").apply()
            @Suppress("DEPRECATION")
            val confirm=intent.getParcelableExtra<Intent>(Intent.EXTRA_INTENT)?:return
            confirm.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            if(MainActivity.visible){context.startActivity(confirm);return}
            if(Build.VERSION.SDK_INT>=26)manager.createNotificationChannel(NotificationChannel(
                "updates","Updates",NotificationManager.IMPORTANCE_DEFAULT))
            @Suppress("DEPRECATION")
            val note=if(Build.VERSION.SDK_INT>=26) Notification.Builder(context,"updates") else Notification.Builder(context)
            val action=PendingIntent.getActivity(context,intent.getIntExtra("session",0),confirm,
                PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
            if(manager.areNotificationsEnabled())manager.notify(id.hashCode(),note
                .setSmallIcon(android.R.drawable.stat_sys_download_done).setContentTitle("Update bevestigen")
                .setContentText(id).setAutoCancel(true).setContentIntent(action).build())
        }else{
            val ok=status==PackageInstaller.STATUS_SUCCESS
            prefs.edit().putString(id,if(ok)"" else "Installatie gestopt. Probeer opnieuw.")
                .putLong("defer."+id,if(ok)0L else version).apply()
        }
    }
}
