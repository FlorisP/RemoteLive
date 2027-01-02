package nl.florisp.remotelive

import android.content.ActivityNotFoundException
import android.content.ClipData
import android.content.Intent
import android.net.Uri
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.view.WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel

class MainActivity : FlutterActivity() {
    companion object {
        @Volatile var visible=false
        @Volatile var playing=false
    }
    override fun onResume(){ super.onResume(); visible=true }
    override fun onPause(){ visible=false; super.onPause() }

    private var prepared: Uri? = null

    private fun shareApk() {
        check(visible && !isFinishing && !isDestroyed)
        val uri=checkNotNull(prepared)
        prepared=null
        val send=Intent(Intent.ACTION_SEND).apply {
            type="application/vnd.android.package-archive"
            putExtra(Intent.EXTRA_STREAM,uri)
            clipData=ClipData.newRawUri("APK",uri)
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        }
        try {
            startActivity(send.setPackage("com.whatsapp"))
        } catch (_:ActivityNotFoundException) {
            startActivity(Intent.createChooser(send.setPackage(null),"APK delen"))
        }
    }

    override fun configureFlutterEngine(engine: FlutterEngine) {
        super.configureFlutterEngine(engine)
        val updates=Updates(applicationContext)
        MethodChannel(engine.dartExecutor.binaryMessenger,"remotelive/updates")
            .setMethodCallHandler { call,result ->
                when(call.method){
                    "server" -> {
                        updates.server(call.arguments as String)
                        if(updates.enabled && updates.allowed) downloads.submit { updates.run("auto") }
                        result.success(null)
                    }
                    "settings" -> result.success(mapOf("auto" to updates.enabled,"allowed" to updates.allowed))
                    "permission" -> {
                        if(android.os.Build.VERSION.SDK_INT>=26)startActivity(android.content.Intent(
                            android.provider.Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,android.net.Uri.parse("package:"+packageName)))
                        result.success(null)
                    }
                    "auto" -> {
                        val on=call.arguments==true
                        updates.schedule(on)
                        if(on){
                            if(android.os.Build.VERSION.SDK_INT>=33)requestPermissions(arrayOf("android.permission.POST_NOTIFICATIONS"),71)
                            downloads.submit { updates.run("auto") }
                        }
                        result.success(null)
                    }
                    "run" -> { val target=call.arguments as String
                        downloads.submit { updates.run(target) }; result.success(null) }
                    "prepareShare" -> {
                        val id=call.argument<String>("id").orEmpty()
                        val hash=call.argument<String>("hash").orEmpty()
                        downloads.submit {
                            val data=runCatching { updates.prepareShare(id,hash) }
                            runOnUiThread {
                                data.fold({ uri ->
                                    prepared=uri
                                    result.success(uri.toString())
                                },{ result.error("download","APK niet beschikbaar",null) })
                            }
                        }
                    }
                    "share" -> {
                        if(prepared?.toString()!=call.arguments || prepared==null) {
                            result.error("share","Geen APK",null)
                        } else {
                            runCatching { shareApk() }.fold({result.success(null)},
                                {result.error("share","Geen deelapp",null)})
                        }
                    }
                    "list" -> Thread {
                        val data=runCatching { updates.list() }
                        runOnUiThread { data.fold({result.success(it)},{result.error("offline","Geen buildlijst",null)}) }
                    }.start()
                    else -> result.notImplemented()
                }
            }
        MethodChannel(engine.dartExecutor.binaryMessenger, "remotelive/screen")
            .setMethodCallHandler { call, result ->
                if (call.method == "vpn") {
                    val cm = getSystemService(ConnectivityManager::class.java)
                    val network = cm.activeNetwork
                    val vpn = cm.getNetworkCapabilities(network)
                        ?.hasTransport(NetworkCapabilities.TRANSPORT_VPN) == true
                    val links = cm.getLinkProperties(network)
                    result.success(if (vpn && links != null) {
                        mapOf("local" to links.linkAddresses.map { it.address.hostAddress },
                            "domains" to links.domains.orEmpty())
                    } else null)
                } else if (call.method != "awake") {
                    result.notImplemented()
                } else {
                    playing = call.arguments == true
                    if (playing) window.addFlags(FLAG_KEEP_SCREEN_ON)
                    else window.clearFlags(FLAG_KEEP_SCREEN_ON)
                    result.success(null)
                }
            }
    }
}
