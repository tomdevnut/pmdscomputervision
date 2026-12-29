import 'dart:convert';
import 'dart:io';

import 'package:cad_match_webapp/scan_result.dart';
import 'package:cad_match_webapp/shared_utils.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  test('reads what the backend writes', () {
    final file = File('../cad_match/test/fixtures/stats.json');
    final result = ScanResult.fromMap(
      jsonDecode(file.readAsStringSync()) as Map<String, dynamic>,
    );
    expect(result.verdict, Verdict.fail);
    expect(result.reasons, isNotEmpty);
    expect(formatMm(-0.456, signed: true), '−0.46 mm');
  });

  testWidgets('confirmation runs the action once', (tester) async {
    var calls = 0;
    await tester.pumpWidget(
      MaterialApp(
        home: Builder(
          builder: (context) => TextButton(
            onPressed: () => showConfirmationDialog(
              context: context,
              onConfirm: () => calls++,
            ),
            child: const Text('open'),
          ),
        ),
      ),
    );
    await tester.tap(find.text('open'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('YES'));
    await tester.pumpAndSettle();
    expect(calls, 1);
  });
}
