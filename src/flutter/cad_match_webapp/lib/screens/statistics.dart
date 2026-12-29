import 'package:flutter/material.dart';
import '../scan_result.dart';
import '../shared_utils.dart';
import 'package:firebase_storage/firebase_storage.dart';
import 'package:cloud_firestore/cloud_firestore.dart';
import 'dart:js_interop';
import 'three_d_viewer.dart';

@JS('window.open')
external void openUrl(String url, String target);

class Statistics extends StatefulWidget {
  final String scanid;
  const Statistics({super.key, required this.scanid});

  @override
  State<Statistics> createState() => _StatisticsState();
}

class _StatisticsState extends State<Statistics> {
  Future<DocumentSnapshot>? _scanDataFuture;

  @override
  void initState() {
    super.initState();
    _scanDataFuture = FirebaseFirestore.instance
        .collection('stats')
        .doc(widget.scanid)
        .get();
  }

  Future<void> _openFile(String suffix) async {
    try {
      final ref = FirebaseStorage.instance.ref().child(
        'comparisons/${widget.scanid}$suffix',
      );
      final url = await ref.getDownloadURL();

      openUrl(url, '_blank');
    } on FirebaseException catch (e) {
      if (e.code == 'object-not-found') {
        if (mounted) {
          ScaffoldMessenger.of(context).showSnackBar(
            SnackBar(
              content: Text('The file was not found.'),
              backgroundColor: AppColors.red,
            ),
          );
        }
      } else {
        if (mounted) {
          ScaffoldMessenger.of(context).showSnackBar(
            SnackBar(
              content: Text(
                'An error occurred while downloading the file: ${e.message}',
              ),
              backgroundColor: AppColors.red,
            ),
          );
        }
      }
    } catch (e) {
      if (mounted) {
        showResultDialog(context, 'Error', 'An unexpected error occurred: $e');
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: AppColors.backgroundColor,
      body: SafeArea(
        child: SingleChildScrollView(
          padding: const EdgeInsets.symmetric(horizontal: 40, vertical: 60),
          child: FutureBuilder<DocumentSnapshot>(
            future: _scanDataFuture,
            builder: (context, snapshot) {
              if (snapshot.connectionState == ConnectionState.waiting) {
                return const Center(
                  child: CircularProgressIndicator(color: AppColors.primary),
                );
              }
              if (snapshot.hasError) {
                return Center(child: Text('Error: ${snapshot.error}'));
              }

              if (!snapshot.hasData || !snapshot.data!.exists) {
                return const Center(
                  child: Text('No statistics found for this scan.'),
                );
              }

              final statistics = snapshot.data!.data() as Map<String, dynamic>?;

              if (statistics == null || statistics.isEmpty) {
                return Center(
                  child: Column(
                    mainAxisAlignment: MainAxisAlignment.center,
                    children: [
                      buildTopBar(context, title: 'SCAN STATISTICS'),
                      SizedBox(height: 40),
                      Icon(Icons.info, size: 48, color: AppColors.primary),
                      SizedBox(height: 16),
                      Text('No statistics available for this scan.'),
                    ],
                  ),
                );
              }

              return _buildResult(ScanResult.fromMap(statistics));
            },
          ),
        ),
      ),
    );
  }

  Widget _buildResult(ScanResult result) {
    final figures = [
      ('Surface Within Tolerance', formatPercent(result.conformity)),
      ('Surface Scanned', formatPercent(result.coverage)),
      ('Tolerance', '± ${formatMm(result.tolerance)}'),
      ('Measuring Uncertainty', '± ${formatMm(result.uncertainty)}'),
      ('Average Deviation', formatMm(result.average, signed: true)),
      ('Most Material Missing', formatMm(result.minimum, signed: true)),
      ('Most Extra Material', formatMm(result.maximum, signed: true)),
      ('Standard Deviation', formatMm(result.standardDeviation)),
    ];
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        buildTopBar(context, title: 'SCAN STATISTICS'),
        const SizedBox(height: 24),
        _buildVerdict(result),
        const SizedBox(height: 24),
        Wrap(
          spacing: 12,
          runSpacing: 12,
          children: [
            _buildAction('Open 3D Viewer', Icons.view_in_ar, () {
              Navigator.push(
                context,
                MaterialPageRoute(
                  builder: (context) => ThreeViewerPage(
                    id: widget.scanid,
                    tolerance: result.tolerance ?? 1,
                  ),
                ),
              );
            }),
            _buildAction(
              'Open Report',
              Icons.description,
              () => _openFile('.report.html'),
            ),
            _buildAction(
              'Download Heatmap',
              Icons.download,
              () => _openFile('.ply'),
            ),
          ],
        ),
        const SizedBox(height: 32),
        LayoutBuilder(
          builder: (context, constraints) {
            final columns = constraints.maxWidth > 800 ? 4 : 2;
            final width =
                (constraints.maxWidth - 24.0 * (columns - 1)) / columns;
            return Wrap(
              spacing: 24,
              runSpacing: 24,
              children: [
                for (final (label, value) in figures)
                  SizedBox(width: width, child: _buildFigure(label, value)),
              ],
            );
          },
        ),
        if (result.features.isNotEmpty) ...[
          const SizedBox(height: 40),
          _buildFeatures(result.features),
        ],
      ],
    );
  }

  Widget _buildAction(String label, IconData icon, VoidCallback onTap) {
    // buildButton fills the width it gets; here it must stay as wide as its text.
    return IntrinsicWidth(
      child: buildButton(label: label, icon: icon, onTap: onTap),
    );
  }

  Widget _buildVerdict(ScanResult result) {
    final (icon, color) = switch (result.verdict) {
      Verdict.pass => (Icons.check_circle, AppColors.green),
      Verdict.fail => (Icons.cancel, AppColors.red),
      _ => (Icons.help, AppColors.yellowText),
    };
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(24),
      decoration: BoxDecoration(
        color: AppColors.white,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: color, width: 2),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Icon(icon, color: color, size: 32),
              const SizedBox(width: 12),
              Expanded(
                child: Text(
                  result.verdict?.label ?? 'No verdict for this scan',
                  style: TextStyle(
                    color: color,
                    fontSize: 24,
                    fontWeight: FontWeight.w700,
                  ),
                ),
              ),
            ],
          ),
          for (final line in [...result.reasons, ...result.warnings])
            Padding(
              padding: const EdgeInsets.only(top: 8),
              child: Text(line, style: const TextStyle(fontSize: 16)),
            ),
        ],
      ),
    );
  }

  Widget _buildFigure(String label, String value) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          label,
          style: const TextStyle(color: AppColors.textSecondary, fontSize: 14),
        ),
        const SizedBox(height: 4),
        Text(
          value,
          style: const TextStyle(
            color: AppColors.textPrimary,
            fontSize: 22,
            fontWeight: FontWeight.w600,
          ),
        ),
      ],
    );
  }

  Widget _buildFeatures(List<FeatureCheck> features) {
    Color statusColor(FeatureCheck feature) => feature.isBad
        ? AppColors.red
        : feature.status == 'ok'
        ? AppColors.green
        : AppColors.textSecondary;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        const Text(
          'Holes, bosses and planes',
          style: TextStyle(fontSize: 20, fontWeight: FontWeight.w600),
        ),
        const SizedBox(height: 12),
        for (final feature in features) ...[
          const Divider(height: 1, color: AppColors.borderGray),
          Padding(
            padding: const EdgeInsets.symmetric(vertical: 12),
            child: Row(
              children: [
                SizedBox(
                  width: 110,
                  child: Text(
                    feature.name,
                    style: const TextStyle(fontWeight: FontWeight.w600),
                  ),
                ),
                SizedBox(
                  width: 90,
                  child: Text(
                    feature.statusLabel,
                    style: TextStyle(
                      color: statusColor(feature),
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                ),
                Expanded(child: Text(feature.details)),
              ],
            ),
          ),
        ],
      ],
    );
  }
}
