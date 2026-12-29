/// The outcome of an inspection, as the backend writes it in `stats/{scanId}`.
///
/// Keep in step with `stats_document` in src/server/app/repository.py, and with
/// the copy of this file in the other app.
library;

enum Verdict {
  pass('Within tolerance'),
  fail('Out of tolerance'),
  inconclusive('Cannot tell from this scan');

  const Verdict(this.label);
  final String label;

  /// Null for results computed before verdicts existed.
  static Verdict? parse(Object? value) {
    for (final verdict in values) {
      if (verdict.name == value) return verdict;
    }
    return null;
  }
}

class FeatureCheck {
  const FeatureCheck({
    required this.name,
    required this.status,
    required this.details,
  });

  factory FeatureCheck.fromMap(Map<String, dynamic> map) {
    final measurements = (map['measurements'] as List? ?? const [])
        .cast<Map<String, dynamic>>();
    final details = [
      for (final m in measurements)
        if (m['unit'] == 'mm') _describe(m),
    ];
    return FeatureCheck(
      name: map['name'] as String? ?? '',
      status: map['status'] as String? ?? 'not_seen',
      details: details.isEmpty
          ? map['message'] as String? ?? ''
          : details.join(' · '),
    );
  }

  final String name;

  /// ok, out, missing, uncertain or not_seen.
  final String status;
  final String details;

  bool get isBad => status == 'out' || status == 'missing';

  String get statusLabel => switch (status) {
    'ok' => 'OK',
    'out' => 'Out',
    'missing' => 'Missing',
    'uncertain' => 'Unclear',
    _ => 'Not seen',
  };

  static String _describe(Map<String, dynamic> measurement) {
    final measured = (measurement['measured'] as num?)?.toDouble() ?? 0;
    final nominal = (measurement['nominal'] as num?)?.toDouble() ?? 0;
    final label = measurement['label'];
    return nominal == 0
        ? '$label ${formatSigned(measured)} mm'
        : '$label ${measured.toStringAsFixed(2)} mm, '
              'drawn ${nominal.toStringAsFixed(2)} mm';
  }
}

/// Lengths are in millimetres and shares in percent. A null value was not computed.
class ScanResult {
  const ScanResult({
    this.verdict,
    this.reasons = const [],
    this.warnings = const [],
    this.features = const [],
    this.conformity,
    this.coverage,
    this.average,
    this.minimum,
    this.maximum,
    this.standardDeviation,
    this.tolerance,
    this.uncertainty,
  });

  factory ScanResult.fromMap(Map<String, dynamic> map) {
    double? number(String key) => (map[key] as num?)?.toDouble();
    List<String> texts(String key) =>
        (map[key] as List? ?? const []).cast<String>().toList();
    return ScanResult(
      verdict: Verdict.parse(map['verdict']),
      reasons: texts('reasons'),
      warnings: texts('warnings'),
      features: [
        for (final feature in map['features'] as List? ?? const [])
          FeatureCheck.fromMap(feature as Map<String, dynamic>),
      ],
      conformity: number('accuracy'),
      coverage: number('coverage'),
      average: number('avg_deviation'),
      minimum: number('min_deviation'),
      maximum: number('max_deviation'),
      standardDeviation: number('std_deviation'),
      tolerance: number('tolerance'),
      uncertainty: number('uncertainty'),
    );
  }

  final Verdict? verdict;
  final List<String> reasons;
  final List<String> warnings;
  final List<FeatureCheck> features;

  /// Share of the scanned surface within tolerance.
  final double? conformity;

  /// Share of the part that the scan covers.
  final double? coverage;
  final double? average;
  final double? minimum;
  final double? maximum;
  final double? standardDeviation;
  final double? tolerance;
  final double? uncertainty;
}

String formatSigned(double value, [int digits = 2]) =>
    '${value < 0 ? '−' : '+'}${value.abs().toStringAsFixed(digits)}';

String formatMm(double? value, {bool signed = false}) {
  if (value == null) return '—';
  final text = signed ? formatSigned(value) : value.toStringAsFixed(2);
  return '$text mm';
}

String formatPercent(double? value) =>
    value == null ? '—' : '${value.toStringAsFixed(1)}%';
