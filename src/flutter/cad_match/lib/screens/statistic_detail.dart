import 'package:flutter/material.dart';
import '../scan_result.dart';
import '../utils.dart';
import 'ply_viewer_page.dart';

class StatisticDetailPage extends StatelessWidget {
  final String name;
  final String scanId;
  final ScanResult result;

  const StatisticDetailPage({
    super.key,
    required this.name,
    required this.scanId,
    required this.result,
  });

  static Color _verdictColor(Verdict? verdict) => switch (verdict) {
    Verdict.pass => AppColors.success,
    Verdict.fail => AppColors.error,
    _ => AppColors.warningText,
  };

  static IconData _verdictIcon(Verdict? verdict) => switch (verdict) {
    Verdict.pass => Icons.check_circle_rounded,
    Verdict.fail => Icons.cancel_rounded,
    _ => Icons.help_rounded,
  };

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: AppColors.primary,
      appBar: AppBar(
        backgroundColor: Colors.transparent,
        elevation: 0,
        foregroundColor: AppColors.buttonText,
        title: Text(
          name,
          style: const TextStyle(fontSize: 20, fontWeight: FontWeight.bold),
        ),
      ),
      body: SafeArea(
        bottom: false,
        child: Container(
          width: double.infinity,
          height: double.infinity,
          margin: const EdgeInsets.only(top: 20),
          decoration: const BoxDecoration(
            color: AppColors.backgroundColor,
            borderRadius: BorderRadius.vertical(top: Radius.circular(30)),
          ),
          child: ListView(
            padding: const EdgeInsets.fromLTRB(24, 32, 24, 40),
            children: [
              _buildVerdict(),
              const SizedBox(height: 24),
              buildButton(
                'VIEW 3D COMPARISON',
                onPressed: () => Navigator.of(context).push(
                  MaterialPageRoute(
                    builder: (_) => PlyViewerPage(
                      scanId: scanId,
                      tolerance: result.tolerance,
                    ),
                  ),
                ),
              ),
              const SizedBox(height: 24),
              _buildFigures(),
              if (result.features.isNotEmpty) ...[
                const SizedBox(height: 24),
                _buildFeatures(),
              ],
            ],
          ),
        ),
      ),
    );
  }

  Widget _buildCard({required List<Widget> children}) {
    return Container(
      padding: const EdgeInsets.all(20),
      decoration: BoxDecoration(
        color: AppColors.cardBackground,
        borderRadius: BorderRadius.circular(16),
        boxShadow: const [
          BoxShadow(
            color: AppColors.shadows,
            blurRadius: 10,
            offset: Offset(0, 5),
          ),
        ],
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: children,
      ),
    );
  }

  Widget _buildVerdict() {
    final color = _verdictColor(result.verdict);
    return _buildCard(
      children: [
        Row(
          children: [
            Icon(_verdictIcon(result.verdict), color: color, size: 32),
            const SizedBox(width: 12),
            Expanded(
              child: Text(
                result.verdict?.label ?? 'No verdict for this scan',
                style: TextStyle(
                  color: color,
                  fontSize: 22,
                  fontWeight: FontWeight.bold,
                ),
              ),
            ),
          ],
        ),
        for (final line in [...result.reasons, ...result.warnings])
          Padding(
            padding: const EdgeInsets.only(top: 12),
            child: Text(
              line,
              style: const TextStyle(color: AppColors.textPrimary, height: 1.4),
            ),
          ),
      ],
    );
  }

  Widget _buildFigures() {
    final tolerance = result.tolerance == null
        ? '—'
        : '± ${formatMm(result.tolerance)}';
    final uncertainty = result.uncertainty == null
        ? '—'
        : '± ${formatMm(result.uncertainty)}';
    final rows = [
      ('Surface within tolerance', formatPercent(result.conformity)),
      ('Surface scanned', formatPercent(result.coverage)),
      ('Tolerance', tolerance),
      ('Measuring uncertainty', uncertainty),
      ('Average deviation', formatMm(result.average, signed: true)),
      ('Most material missing', formatMm(result.minimum, signed: true)),
      ('Most extra material', formatMm(result.maximum, signed: true)),
      ('Standard deviation', formatMm(result.standardDeviation)),
    ];
    return _buildCard(
      children: [
        for (final (index, (label, value)) in rows.indexed) ...[
          if (index > 0) const Divider(height: 24),
          Row(
            children: [
              Expanded(
                child: Text(
                  label,
                  style: const TextStyle(color: AppColors.textSecondary),
                ),
              ),
              Text(
                value,
                style: const TextStyle(
                  color: AppColors.textPrimary,
                  fontWeight: FontWeight.bold,
                ),
              ),
            ],
          ),
        ],
      ],
    );
  }

  Widget _buildFeatures() {
    return _buildCard(
      children: [
        const Text(
          'Holes, bosses and planes',
          style: TextStyle(
            color: AppColors.textPrimary,
            fontSize: 18,
            fontWeight: FontWeight.bold,
          ),
        ),
        for (final feature in result.features) ...[
          const Divider(height: 24),
          Row(
            children: [
              Expanded(
                child: Text(
                  feature.name,
                  style: const TextStyle(
                    color: AppColors.textPrimary,
                    fontWeight: FontWeight.bold,
                  ),
                ),
              ),
              Text(
                feature.statusLabel,
                style: TextStyle(
                  fontWeight: FontWeight.bold,
                  color: feature.isBad
                      ? AppColors.error
                      : feature.status == 'ok'
                      ? AppColors.success
                      : AppColors.textSecondary,
                ),
              ),
            ],
          ),
          const SizedBox(height: 4),
          Text(
            feature.details,
            style: const TextStyle(color: AppColors.textSecondary),
          ),
        ],
      ],
    );
  }
}
