import 'dart:async';
import 'package:flutter/services.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:remotelive/updates.dart';

void main() {
  test('Only compatible older installed versions are updates', () {
    for (final old in [0, 1, 2, 3]) {
      for (final compatible in [true, false]) {
        expect(
          needsUpdate({'old': old, 'version': 2, 'compatible': compatible}),
          old == 1 && compatible,
        );
      }
    }
  });
  testWidgets('List separates first installs from batch updates', (
    tester,
  ) async {
    final calls = <String>[];
    final messenger =
        TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
    messenger.setMockMethodCallHandler(updates, (call) async {
      switch (call.method) {
        case 'settings':
          return {'auto': false, 'allowed': true};
        case 'list':
          return [
            for (int i = 0; i < 3; i++)
              {
                'name': i == 1 ? 'RemoteLive' : 'Game $i',
                'id': [
                  'com.TanoshiMobile.Wordfitt',
                  'nl.florisp.remotelive',
                  'com.tanoshimobile.game2',
                ][i],
                'old': i,
                'version': 2,
                'compatible': true,
                'size': 1234,
                'message': '',
              },
          ];
        case 'run':
          calls.add(call.arguments as String);
      }
      return null;
    });
    addTearDown(() => messenger.setMockMethodCallHandler(updates, null));
    await tester.pumpWidget(const MaterialApp(home: UpdatesPage()));
    await tester.pumpAndSettle();
    expect(find.text('RemoteLive'), findsOneWidget);
    expect(find.text('Apps'), findsOneWidget);
    expect(find.text('Games'), findsOneWidget);
    for (final name in ['Game 0', 'Game 2']) {
      expect(
        tester.getTopLeft(find.text(name)).dy,
        greaterThan(tester.getTopLeft(find.text('Games')).dy),
      );
    }
    expect(find.text('Installeren'), findsOneWidget);
    expect(find.text('Bijwerken'), findsOneWidget);
    await tester.tap(find.text('Alles bijwerken'));
    await tester.pump();
    expect(calls, ['all']);
    await tester.pumpWidget(const SizedBox());
  });
  for (final old in [0, 1, 2]) {
    testWidgets(
      'Share build without installer permission, installed build $old',
      (tester) async {
        final messenger =
            TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
        final calls = <MethodCall>[];
        final ready = Completer<String>();
        messenger.setMockMethodCallHandler(updates, (call) async {
          if (call.method == 'settings') {
            return {'auto': false, 'allowed': false};
          }
          if (call.method == 'list') {
            return [
              {
                'name': 'Example',
                'id': 'com.tanoshimobile.example',
                'old': old,
                'version': 2,
                'compatible': true,
                'hash': 'expected',
                'size': 42000,
                'message': '',
              },
            ];
          }
          calls.add(call);
          if (call.method == 'prepareShare') return ready.future;
          return null;
        });
        addTearDown(() => messenger.setMockMethodCallHandler(updates, null));
        await tester.pumpWidget(const MaterialApp(home: UpdatesPage()));
        await tester.pumpAndSettle();
        await tester.tap(find.text('APK delen'));
        await tester.pump();
        expect(find.text('APK ophalen…'), findsOneWidget);
        expect(calls.single.method, 'prepareShare');
        expect(calls.single.arguments, {
          'id': 'com.tanoshimobile.example',
          'hash': 'expected',
        });
        ready.complete('verified');
        await tester.pumpAndSettle();
        expect(calls.map((c) => c.method), ['prepareShare', 'share']);
        expect(calls.last.arguments, 'verified');
        await tester.pumpWidget(const SizedBox());
      },
    );
  }

  testWidgets('Refuse incompatible app and stop on failed verification', (
    tester,
  ) async {
    final messenger =
        TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
    final calls = <String>[];
    messenger.setMockMethodCallHandler(updates, (call) async {
      if (call.method == 'settings') return {'auto': false, 'allowed': true};
      if (call.method == 'list') {
        return [
          for (final ok in [true, false])
            {
              'name': 'App $ok',
              'id': 'nl.example.app$ok',
              'compatible': ok,
              'old': 2,
              'version': 2,
              'size': 123,
              'hash': 'hash',
              'message': '',
            },
        ];
      }
      calls.add(call.method);
      throw PlatformException(code: 'download');
    });
    addTearDown(() => messenger.setMockMethodCallHandler(updates, null));
    await tester.pumpWidget(const MaterialApp(home: UpdatesPage()));
    await tester.pumpAndSettle();
    expect(find.textContaining('Andere ondertekening'), findsOneWidget);
    expect(find.text('APK delen'), findsOneWidget);
    await tester.tap(find.text('APK delen'));
    await tester.pumpAndSettle();
    expect(calls, ['prepareShare']);
    expect(
      find.textContaining('APK ophalen of controleren mislukt'),
      findsOneWidget,
    );
    await tester.pumpWidget(const SizedBox());
  });
}
