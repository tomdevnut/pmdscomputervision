import 'dart:io';
import 'package:firebase_auth/firebase_auth.dart';
import 'package:firebase_storage/firebase_storage.dart';
import 'package:flutter/material.dart';
import 'package:uuid/uuid.dart';
import '../utils.dart';

/// How the scan was taken. The backend trusts photos far more than LiDAR.
enum ScanSource {
  lidar('LiDAR scan'),
  photogrammetry('Guided photos');

  const ScanSource(this.label);
  final String label;
}

class SendScanPage extends StatefulWidget {
  final Map<String, dynamic> payload;

  /// Temporary PLY file; this page deletes it when it is no longer needed.
  final String filePath;
  final ScanSource source;

  const SendScanPage({
    super.key,
    required this.payload,
    required this.filePath,
    required this.source,
  });

  @override
  State<SendScanPage> createState() => _SendScanPageState();
}

class _SendScanPageState extends State<SendScanPage> {
  /// Null while nothing is being sent.
  double? _uploadProgress;

  bool get _isProcessing => _uploadProgress != null;
  File get _file => File(widget.filePath);

  Future<void> _upload() async {
    final user = FirebaseAuth.instance.currentUser;
    if (user == null) throw Exception('User not authenticated.');
    final scanId = const Uuid().v4();
    final task = FirebaseStorage.instance
        .ref('scans/$scanId.ply')
        .putFile(
          _file,
          SettableMetadata(
            customMetadata: {
              'user': user.uid,
              'step': widget.payload['stepId'] as String,
              'scan_name': widget.payload['name'] as String,
              'source': widget.source.name,
              'units': 'm',
            },
          ),
        );
    final progress = task.snapshotEvents.listen((snapshot) {
      if (mounted && snapshot.totalBytes > 0) {
        setState(
          () =>
              _uploadProgress = snapshot.bytesTransferred / snapshot.totalBytes,
        );
      }
    });
    try {
      await task;
    } finally {
      await progress.cancel();
    }
  }

  Future<void> _confirmAndUpload() async {
    if (_isProcessing) return;
    setState(() => _uploadProgress = 0);
    try {
      await _upload();
      await _deleteFile();
      if (!mounted) return;
      showMessage(
        context,
        'Upload successful! Your scan is being processed.',
        isError: false,
      );
      Navigator.of(context).popUntil((route) => route.isFirst);
    } catch (error) {
      debugPrint('Upload failed: $error');
      // The file is still there, so the user can simply try again.
      if (mounted) {
        showMessage(context, 'Upload failed. Check the connection and retry.');
      }
    } finally {
      if (mounted) setState(() => _uploadProgress = null);
    }
  }

  Future<void> _deleteFile() async {
    try {
      await _file.delete();
    } on FileSystemException catch (error) {
      debugPrint('Temporary scan not deleted: $error');
    }
  }

  Future<void> _discardScan() async {
    if (_isProcessing) return;
    await _deleteFile();
    if (mounted) Navigator.of(context).popUntil((route) => route.isFirst);
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: AppColors.primary,
      appBar: AppBar(
        backgroundColor: Colors.transparent,
        elevation: 0,
        foregroundColor: AppColors.buttonText,
        title: const Text(
          'Confirm Scan',
          style: TextStyle(fontWeight: FontWeight.bold),
        ),
        centerTitle: true,
        automaticallyImplyLeading: false, // Rimuove il pulsante "indietro"
      ),
      body: SafeArea(
        bottom: false,
        child: Container(
          width: double.infinity,
          height: double.infinity,
          decoration: const BoxDecoration(
            color: AppColors.backgroundColor,
            borderRadius: BorderRadius.only(
              topLeft: Radius.circular(30),
              topRight: Radius.circular(30),
            ),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Expanded(
                child: ListView(
                  padding: const EdgeInsets.fromLTRB(24, 32, 24, 24),
                  children: [
                    const Text(
                      'Scan Summary',
                      style: TextStyle(
                        color: AppColors.textPrimary,
                        fontWeight: FontWeight.bold,
                        fontSize: 22,
                      ),
                    ),
                    const SizedBox(height: 8),
                    const Text(
                      'Please review the scan details before uploading.',
                      style: TextStyle(
                        color: AppColors.textSecondary,
                        fontSize: 16,
                      ),
                    ),
                    const SizedBox(height: 32),
                    Container(
                      padding: const EdgeInsets.symmetric(
                        vertical: 8,
                        horizontal: 16,
                      ),
                      decoration: BoxDecoration(
                        color: AppColors.cardBackground,
                        borderRadius: BorderRadius.circular(16),
                        boxShadow: [
                          BoxShadow(
                            color: AppColors.shadows,
                            blurRadius: 10,
                            offset: const Offset(0, 5),
                          ),
                        ],
                      ),
                      child: Column(
                        children: [
                          _buildInfoRow(
                            Icons.label_outline_rounded,
                            'Name',
                            widget.payload['name'] ?? 'N/A',
                          ),
                          const Divider(),
                          _buildInfoRow(
                            Icons.file_copy_outlined,
                            'Step',
                            widget.payload['stepName'] ?? 'N/A',
                          ),
                          const Divider(),
                          _buildInfoRow(
                            Icons.view_in_ar_rounded,
                            'Method',
                            widget.source.label,
                          ),
                          const Divider(),
                          _buildInfoRow(
                            Icons.sd_storage_outlined,
                            'Size',
                            '${(_file.lengthSync() / 1e6).toStringAsFixed(1)} MB',
                          ),
                        ],
                      ),
                    ),
                  ],
                ),
              ),
              Padding(
                padding: const EdgeInsets.fromLTRB(24, 0, 24, 16),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    if (_isProcessing) ...[
                      LinearProgressIndicator(value: _uploadProgress),
                      const SizedBox(height: 16),
                    ],
                    buildButton(
                      'CONFIRM & UPLOAD',
                      isLoading: _isProcessing,
                      onPressed: _confirmAndUpload,
                    ),
                    const SizedBox(height: 8),
                    TextButton(
                      onPressed: _isProcessing ? null : _discardScan,
                      style: TextButton.styleFrom(
                        foregroundColor: AppColors.error,
                        shape: RoundedRectangleBorder(
                          borderRadius: BorderRadius.circular(30),
                        ),
                      ),
                      child: const Text('Discard'),
                    ),
                  ],
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _buildInfoRow(IconData icon, String label, String value) {
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 12.0),
      child: Row(
        children: [
          Icon(icon, color: AppColors.textSecondary, size: 20),
          const SizedBox(width: 16),
          Text(label, style: const TextStyle(color: AppColors.textSecondary)),
          const Spacer(),
          Expanded(
            child: Text(
              value,
              style: const TextStyle(
                color: AppColors.textPrimary,
                fontWeight: FontWeight.bold,
              ),
              textAlign: TextAlign.end,
              overflow: TextOverflow.ellipsis,
            ),
          ),
        ],
      ),
    );
  }
}
