import 'dart:async';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

const updates = MethodChannel('remotelive/updates');

class UpdatesPage extends StatefulWidget {
  const UpdatesPage({super.key});
  @override
  State<UpdatesPage> createState() => _UpdatesPageState();
}

bool needsUpdate(Map row) =>
    row['compatible'] == true && row['old'] > 0 && row['old'] < row['version'];

class _UpdatesPageState extends State<UpdatesPage> with WidgetsBindingObserver {
  List<Map> games = [];
  bool auto = false,
      allowed = false,
      busy = false,
      failed = false,
      loaded = false;
  Timer? timer;
  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    refresh();
    timer = Timer.periodic(const Duration(seconds: 6), (_) => refresh());
  }

  @override
  void dispose() {
    timer?.cancel();
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) refresh();
  }

  Future<void> refresh() async {
    if (busy ||
        WidgetsBinding.instance.lifecycleState == AppLifecycleState.paused) {
      return;
    }
    busy = true;
    try {
      final prefs = await updates.invokeMapMethod<String, bool>('settings');
      final rows = await updates.invokeListMethod<Map>('list');
      if (!mounted) return;
      setState(() {
        auto = prefs!['auto']!;
        allowed = prefs['allowed']!;
        games = rows!..sort((a, b) => a['name'].compareTo(b['name']));
        loaded = true;
        failed = false;
      });
    } on PlatformException {
      if (mounted) setState(() => failed = true);
    } finally {
      busy = false;
    }
  }

  Future<void> run(String target) async {
    if (!allowed) {
      await updates.invokeMethod<void>('permission');
      return;
    }
    await updates.invokeMethod<void>('run', target);
    if (mounted) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(
          content: Text('Download ingepland'),
          duration: Duration(seconds: 2),
        ),
      );
    }
  }

  @override
  Widget build(BuildContext context) => Scaffold(
    appBar: AppBar(
      title: const Text('Apps en games bijwerken'),
      actions: [
        IconButton(
          onPressed: refresh,
          icon: const Icon(Icons.refresh),
          tooltip: 'Vernieuwen',
        ),
      ],
    ),
    body: SafeArea(
      child: RefreshIndicator(
        onRefresh: refresh,
        child: ListView(
          physics: const AlwaysScrollableScrollPhysics(),
          padding: const EdgeInsets.fromLTRB(12, 6, 12, 32),
          children: [
            if (failed)
              const ListTile(
                title: Text('Geen verbinding met de updateserver'),
                subtitle: Text('Controleer Tailscale en of je pc aanstaat.'),
              ),
            if (!loaded && !failed) const LinearProgressIndicator(),
            if (loaded) ...[
              SwitchListTile(
                title: const Text('Automatisch bijwerken'),
                subtitle: const Text(
                  'Alle geïnstalleerde spellen bij openen en op de achtergrond, ook via mobiele data. Android kan om bevestiging vragen.',
                ),
                value: auto,
                onChanged: (value) async {
                  if (value && !allowed) {
                    await updates.invokeMethod<void>('permission');
                    return;
                  }
                  await updates.invokeMethod<void>('auto', value);
                  await refresh();
                },
              ),
              if (!allowed)
                OutlinedButton(
                  onPressed: () => updates.invokeMethod<void>('permission'),
                  child: const Text('Installeren via RemoteLive toestaan'),
                ),
              if (games.any(needsUpdate))
                FilledButton.icon(
                  onPressed: () => run('all'),
                  icon: const Icon(Icons.download),
                  label: const Text('Alles bijwerken'),
                ),
              if (games.isEmpty)
                const ListTile(
                  title: Text('Nog geen gecontroleerde APK’s beschikbaar'),
                ),
              for (final group in ['Apps', 'Games'])
                if (games.any((g) => category(g) == group)) ...[
                  Padding(
                    padding: const EdgeInsets.only(top: 18, bottom: 6),
                    child: Text(
                      group,
                      style: Theme.of(context).textTheme.titleLarge,
                    ),
                  ),
                  for (final game in games.where((g) => category(g) == group))
                    gameTile(game),
                ],
            ],
          ],
        ),
      ),
    ),
  );
  String category(Map g) =>
      (g['id'] as String).startsWith('com.floris.') ? 'Games' : 'Apps';

  Widget gameTile(Map g) {
    final old = g['old'] as int;
    final can = g['compatible'] == true;
    final newer = needsUpdate(g);
    final status = !can
        ? 'Andere ondertekening'
        : old == 0
        ? 'Niet geïnstalleerd'
        : newer
        ? 'Update beschikbaar'
        : 'Actueel';
    final message = g['message'] as String;
    final active = message == 'Downloaden…' || message == 'Installeren…';
    return Card(
      child: ListTile(
        title: Text(g['name']),
        subtitle: Text(
          [
            status,
            if (old > 0) 'Geïnstalleerd: $old',
            if (can && (old == 0 || newer))
              'Build ${g['version']} · ${(g['size'] / 1048576).ceil()} MB',
            if ((old == 0 || newer) && message.isNotEmpty) message,
          ].join('\n'),
        ),
        trailing: can && (old == 0 || newer)
            ? TextButton(
                onPressed: active ? null : () => run(g['id']),
                child: Text(old == 0 ? 'Installeren' : 'Bijwerken'),
              )
            : Icon(
                can ? Icons.check_circle : Icons.warning_amber,
                color: can ? const Color(0xff70f6cc) : Colors.amber,
              ),
      ),
    );
  }
}
