import 'dart:convert';
import 'dart:io';

import 'package:cad_match/scan_result.dart';
import 'package:cad_match/screens/lidar_view.dart';
import 'package:cad_match/screens/statistic_detail.dart';
import 'package:cad_match/utils.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

/// Written by the backend tests, so it always has the real shape.
Map<String, dynamic> backendStats() =>
    jsonDecode(File('test/fixtures/stats.json').readAsStringSync())
        as Map<String, dynamic>;

void main() {
  group('ScanResult', () {
    test('reads what the backend writes', () {
      final result = ScanResult.fromMap(backendStats());
      expect(result.verdict, Verdict.fail);
      expect(result.tolerance, 1);
      expect(result.conformity, inInclusiveRange(90, 100));
      final hole = result.features.firstWhere((f) => f.name == 'Hole 1');
      expect(hole.isBad, isTrue);
      expect(hole.details, contains('drawn 12.00 mm'));
    });

    test('survives results of the first version', () {
      final result = ScanResult.fromMap({'accuracy': 0.004, 'ppwt': 12});
      expect(result.verdict, isNull);
      expect(result.features, isEmpty);
      expect(formatMm(result.average), '—');
    });
  });

  test('LidarStatus tells the user what to do next', () {
    LidarStatus status(String hint, int sides) =>
        LidarStatus.fromMap({'hint': hint, 'sides': sides, 'points': 9000});
    expect(status('scanning', 3).message, contains('Walk'));
    expect(status('scanning', 12).message, contains('save'));
    expect(status('tooFast', 3).message, contains('slow'));
    expect(status('scanning', 3).canSave, isTrue);
    expect(const LidarStatus().canSave, isFalse);
  });

  testWidgets('the clock is readable again after a dark page', (tester) async {
    await tester.pumpWidget(
      MaterialApp(builder: withDarkStatusBar, home: const Scaffold()),
    );
    expect(SystemChrome.latestStyle, SystemUiOverlayStyle.dark);

    final navigator = tester.state<NavigatorState>(find.byType(Navigator));
    navigator.push(
      MaterialPageRoute<void>(
        builder: (_) =>
            Scaffold(appBar: AppBar(backgroundColor: AppColors.primary)),
      ),
    );
    await tester.pumpAndSettle();
    expect(SystemChrome.latestStyle?.statusBarBrightness, Brightness.dark);

    navigator.pop();
    await tester.pumpAndSettle();
    expect(SystemChrome.latestStyle?.statusBarBrightness, Brightness.light);
  });

  testWidgets('result page shows verdict, reasons and units', (tester) async {
    tester.view.physicalSize = const Size(1200, 6000);
    addTearDown(tester.view.reset);
    final result = ScanResult.fromMap(backendStats());
    await tester.pumpWidget(
      MaterialApp(
        home: StatisticDetailPage(name: 'Part 7', scanId: 'x', result: result),
      ),
    );
    expect(find.text('Out of tolerance'), findsOneWidget);
    expect(find.text(result.reasons.first), findsOneWidget);
    expect(find.text('± 1.00 mm'), findsOneWidget);
    expect(find.text('Hole 1'), findsOneWidget);
  });

  group('showConfirmationDialog', () {
    Future<void> open(WidgetTester tester, void Function() onConfirm) async {
      await tester.pumpWidget(
        MaterialApp(
          home: Scaffold(
            body: Builder(
              builder: (context) => TextButton(
                onPressed: () =>
                    showConfirmationDialog(context, 'Sure?', onConfirm),
                child: const Text('open'),
              ),
            ),
          ),
        ),
      );
      await tester.tap(find.text('open'));
      await tester.pumpAndSettle();
    }

    testWidgets('closes only itself', (tester) async {
      var calls = 0;
      await open(tester, () => calls++);
      await tester.tap(find.text('Delete'));
      await tester.pumpAndSettle();
      expect(calls, 1);
      // It used to close the page behind it too, leaving a black screen.
      expect(find.text('open'), findsOneWidget);
      expect(find.text('Sure?'), findsNothing);
    });

    testWidgets('cancel does nothing, and a failure is shown', (tester) async {
      await open(tester, () => throw StateError('no'));
      await tester.tap(find.text('Cancel'));
      await tester.pumpAndSettle();
      expect(find.textContaining('went wrong'), findsNothing);
      await tester.tap(find.text('open'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Delete'));
      await tester.pumpAndSettle();
      expect(find.textContaining('went wrong'), findsOneWidget);
    });
  });
}
