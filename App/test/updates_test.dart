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
                'name': 'Game $i',
                'id': i == 0 ? 'nl.example.app' : 'com.floris.game$i',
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
    expect(find.text('Apps'), findsOneWidget);
    expect(find.text('Games'), findsOneWidget);
    expect(find.text('Installeren'), findsOneWidget);
    expect(find.text('Bijwerken'), findsOneWidget);
    await tester.tap(find.text('Alles bijwerken'));
    await tester.pump();
    expect(calls, ['all']);
    await tester.pumpWidget(const SizedBox());
  });
}
