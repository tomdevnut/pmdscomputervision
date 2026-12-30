import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'lidar_view.dart';
import 'send_scan_page.dart';
import '../utils.dart';

class LidarScannerScreen extends StatefulWidget {
  final Map<String, dynamic> payload;
  const LidarScannerScreen({super.key, required this.payload});

  @override
  State<LidarScannerScreen> createState() => _LidarScannerScreenState();
}

class _LidarScannerScreenState extends State<LidarScannerScreen> {
  final _lidarKey = GlobalKey<LidarViewState>();
  LidarStatus _status = const LidarStatus();
  bool _isScanning = false;
  bool _isSaving = false;

  void _toggleScanning() {
    setState(() => _isScanning = !_isScanning);
    final view = _lidarKey.currentState;
    _isScanning ? view?.start() : view?.stop();
  }

  void _reset() {
    showConfirmationDialog(
      context,
      'Are you sure you want to discard all scanned points?',
      () async => _lidarKey.currentState?.reset(),
      title: 'Reset Scan',
      confirmText: 'Reset',
    );
  }

  Future<void> _save() async {
    setState(() => _isSaving = true);
    try {
      final path = await _lidarKey.currentState!.export();
      if (!mounted) return;
      await Navigator.of(context).push(
        MaterialPageRoute(
          builder: (_) => SendScanPage(
            payload: widget.payload,
            filePath: path,
            source: ScanSource.lidar,
          ),
        ),
      );
    } catch (error) {
      debugPrint('Export failed: $error');
      if (mounted) showMessage(context, 'The scan could not be saved. Retry.');
    } finally {
      if (mounted) setState(() => _isSaving = false);
    }
  }

  void _cancelScan() {
    if (_status.points == 0) {
      Navigator.of(context).pop();
      return;
    }
    showConfirmationDialog(
      context,
      'Are you sure you want to cancel this scan and discard all points?',
      () => Navigator.of(context).pop(),
      title: 'Cancel Scan',
      confirmText: 'Discard',
    );
  }

  @override
  Widget build(BuildContext context) {
    return AnnotatedRegion<SystemUiOverlayStyle>(
      value: SystemUiOverlayStyle.light,
      child: Scaffold(
        backgroundColor: Colors.black,
        body: Stack(
          children: [
            LidarView(
              key: _lidarKey,
              onStatus: (status) => setState(() => _status = status),
            ),
            _buildHeader(),
            _buildFooter(),
          ],
        ),
      ),
    );
  }

  Widget _buildHeader() {
    return Positioned(
      top: 0,
      left: 0,
      right: 0,
      child: Container(
        decoration: BoxDecoration(
          gradient: LinearGradient(
            begin: Alignment.topCenter,
            end: Alignment.bottomCenter,
            colors: [AppColors.blackOverlay, Colors.transparent],
          ),
        ),
        child: SafeArea(
          bottom: false,
          child: Padding(
            padding: const EdgeInsets.only(left: 4, right: 16, top: 4),
            child: Row(
              children: [
                IconButton(
                  icon: const Icon(Icons.close_rounded, color: Colors.white),
                  onPressed: _cancelScan,
                ),
                Expanded(
                  child: Text(
                    widget.payload['name'] ?? 'New Scan',
                    style: const TextStyle(
                      color: Colors.white,
                      fontSize: 18,
                      fontWeight: FontWeight.bold,
                    ),
                    textAlign: TextAlign.center,
                    overflow: TextOverflow.ellipsis,
                  ),
                ),
                const SizedBox(width: 40), // Spazio per bilanciare l'IconButton
              ],
            ),
          ),
        ),
      ),
    );
  }

  Widget _buildFooter() {
    return Positioned(
      bottom: 0,
      left: 0,
      right: 0,
      child: Container(
        decoration: BoxDecoration(
          gradient: LinearGradient(
            begin: Alignment.bottomCenter,
            end: Alignment.topCenter,
            colors: [AppColors.blackOverlay, Colors.transparent],
          ),
        ),
        child: SafeArea(
          top: false,
          child: Padding(
            padding: const EdgeInsets.only(top: 24),
            child: Column(children: [_buildStatusInfo(), _buildControls()]),
          ),
        ),
      ),
    );
  }

  Widget _buildStatusInfo() {
    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: 24.0),
      child: Column(
        children: [
          Text(
            _status.message,
            textAlign: TextAlign.center,
            style: const TextStyle(
              color: Colors.white,
              fontSize: 18,
              fontWeight: FontWeight.bold,
            ),
          ),
          const SizedBox(height: 12),
          LinearProgressIndicator(
            value: _status.sides / _status.totalSides,
            backgroundColor: AppColors.buttonTextSemiTransparent,
            color: _status.sides == _status.totalSides
                ? AppColors.success
                : AppColors.secondary,
            minHeight: 6,
            borderRadius: BorderRadius.circular(3),
            semanticsLabel: 'Sides scanned',
          ),
          const SizedBox(height: 8),
          Text(
            '${_status.sides} of ${_status.totalSides} sides, '
            '${_status.points} points',
            style: const TextStyle(color: Colors.white, fontSize: 14),
          ),
        ],
      ),
    );
  }

  Widget _buildControls() {
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 24, horizontal: 16),
      child: Row(
        mainAxisAlignment: MainAxisAlignment.spaceAround,
        crossAxisAlignment: CrossAxisAlignment.center,
        children: [
          _buildSideButton(
            icon: Icons.refresh_rounded,
            onPressed: _isScanning || _status.points == 0 ? null : _reset,
            label: 'Reset',
          ),
          _buildMainScanButton(),
          _buildSideButton(
            icon: Icons.check_rounded,
            onPressed: _isScanning || _isSaving || !_status.canSave
                ? null
                : _save,
            label: 'Save',
          ),
        ],
      ),
    );
  }

  Widget _buildMainScanButton() {
    return Semantics(
      button: true,
      label: _isScanning ? 'Pause' : 'Scan',
      child: GestureDetector(
        onTap: _status.hint == 'unsupported' ? null : _toggleScanning,
        child: Container(
          width: 80,
          height: 80,
          decoration: BoxDecoration(
            shape: BoxShape.circle,
            color: Colors.white,
            boxShadow: [
              BoxShadow(
                color: AppColors.shadows,
                blurRadius: 10,
                spreadRadius: 2,
              ),
            ],
          ),
          child: Center(
            child: AnimatedContainer(
              duration: const Duration(milliseconds: 200),
              width: _isScanning ? 32 : 70,
              height: _isScanning ? 32 : 70,
              decoration: BoxDecoration(
                color: AppColors.error,
                borderRadius: BorderRadius.circular(_isScanning ? 8 : 35),
              ),
            ),
          ),
        ),
      ),
    );
  }

  Widget _buildSideButton({
    required IconData icon,
    VoidCallback? onPressed,
    required String label,
  }) {
    final bool isEnabled = onPressed != null;
    return Opacity(
      opacity: isEnabled ? 1.0 : 0.4,
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          SizedBox(
            width: 60,
            height: 60,
            child: FilledButton(
              onPressed: onPressed,
              style: FilledButton.styleFrom(
                backgroundColor: AppColors.buttonTextSemiTransparent,
                shape: const CircleBorder(),
                padding: EdgeInsets.zero,
              ),
              child: Icon(icon, color: Colors.white, size: 30),
            ),
          ),
          const SizedBox(height: 8),
          Text(label, style: const TextStyle(color: Colors.white)),
        ],
      ),
    );
  }
}
