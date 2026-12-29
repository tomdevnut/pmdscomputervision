import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:firebase_storage/firebase_storage.dart';
import '../utils.dart';

class PlyViewerPage extends StatefulWidget {
  final String scanId;

  /// Tolerance of the inspection in mm: the colours saturate at twice this value.
  final double? tolerance;
  const PlyViewerPage({super.key, required this.scanId, this.tolerance});

  @override
  State<PlyViewerPage> createState() => _PlyViewerPageState();
}

class _PlyViewerPageState extends State<PlyViewerPage> {
  late Future<String> _plyUrlFuture;

  @override
  void initState() {
    super.initState();
    _plyUrlFuture = _getPlyUrl();
  }

  /// The coloured CAD surface, or the coloured points for older scans.
  Future<String> _getPlyUrl() async {
    final folder = FirebaseStorage.instance.ref('comparisons');
    try {
      return await folder.child('${widget.scanId}.cad.ply').getDownloadURL();
    } on FirebaseException catch (error) {
      if (error.code != 'object-not-found') rethrow;
      return folder.child('${widget.scanId}.ply').getDownloadURL();
    }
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
          '3D Comparison',
          style: TextStyle(fontWeight: FontWeight.bold),
        ),
        centerTitle: true,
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
          child: ClipRRect(
            borderRadius: const BorderRadius.only(
              topLeft: Radius.circular(30),
              topRight: Radius.circular(30),
            ),
            child: FutureBuilder<String>(
              future: _plyUrlFuture,
              builder: (context, snapshot) {
                if (snapshot.connectionState == ConnectionState.waiting) {
                  return const Center(
                    child: CircularProgressIndicator(color: AppColors.primary),
                  );
                }
                if (snapshot.hasError || !snapshot.hasData) {
                  return const Center(
                    child: Text(
                      'Failed to load 3D model.',
                      style: TextStyle(color: AppColors.textSecondary),
                    ),
                  );
                }
                return Column(
                  children: [
                    Expanded(child: PlyViewer(modelUrl: snapshot.data!)),
                    DeviationLegend(tolerance: widget.tolerance),
                  ],
                );
              },
            ),
          ),
        ),
      ),
    );
  }
}

class PlyViewer extends StatefulWidget {
  final String modelUrl;
  const PlyViewer({super.key, required this.modelUrl});

  @override
  State<PlyViewer> createState() => _PlyViewerState();
}

class _PlyViewerState extends State<PlyViewer> {
  bool _isNativeLoading = true;
  bool _hasFailed = false;

  @override
  Widget build(BuildContext context) {
    const String viewType = 'ply_viewer';

    return Stack(
      alignment: Alignment.center,
      children: [
        UiKitView(
          viewType: viewType,
          layoutDirection: TextDirection.ltr,
          creationParamsCodec: const StandardMessageCodec(),
          onPlatformViewCreated: (int id) async {
            final channel = MethodChannel('ply_viewer_$id');
            try {
              await channel.invokeMethod('loadModel', {'url': widget.modelUrl});
              if (mounted) {
                setState(() {
                  _isNativeLoading = false;
                });
              }
            } catch (e) {
              debugPrint('Native viewer: $e');
              if (mounted) {
                setState(() {
                  _isNativeLoading = false;
                  _hasFailed = true;
                });
              }
            }
          },
        ),
        if (_hasFailed)
          const Text(
            'Failed to load 3D model.',
            style: TextStyle(color: AppColors.textSecondary),
          ),
        if (_isNativeLoading)
          Container(
            color: AppColors.backgroundColor.withAlpha(128),
            child: const Center(
              child: CircularProgressIndicator(color: AppColors.primary),
            ),
          ),
      ],
    );
  }
}

/// Same colours as src/server/cadmatch/palette.py.
class DeviationLegend extends StatelessWidget {
  final double? tolerance;
  const DeviationLegend({super.key, this.tolerance});

  static const _colors = [
    Color(0xFF163E94),
    Color(0xFF4285D6),
    Color(0xFFA8C8E2),
    Color(0xFFDEE0DB),
    Color(0xFFF0C4A0),
    Color(0xFFE2703A),
    Color(0xFF9E181E),
  ];
  static const _stops = [0.0, 0.225, 0.375, 0.5, 0.625, 0.775, 1.0];

  @override
  Widget build(BuildContext context) {
    const style = TextStyle(color: AppColors.textSecondary, fontSize: 13);
    final limit = tolerance == null
        ? ''
        : ' ${(2 * tolerance!).toStringAsFixed(1)} mm';
    return SafeArea(
      top: false,
      child: Padding(
        padding: const EdgeInsets.fromLTRB(24, 12, 24, 12),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Container(
              height: 12,
              decoration: BoxDecoration(
                borderRadius: BorderRadius.circular(3),
                gradient: const LinearGradient(colors: _colors, stops: _stops),
              ),
            ),
            const SizedBox(height: 4),
            Row(
              mainAxisAlignment: MainAxisAlignment.spaceBetween,
              children: [
                Text('Missing$limit', style: style),
                const Text('As drawn', style: style),
                Text('Extra$limit', style: style),
              ],
            ),
            const Text('Dark grey: not scanned', style: style),
          ],
        ),
      ),
    );
  }
}
