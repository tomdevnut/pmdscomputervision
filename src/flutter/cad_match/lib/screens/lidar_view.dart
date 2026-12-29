import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/gestures.dart';
import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';

/// Progress of the scan. The points themselves stay on the native side.
@immutable
class LidarStatus {
  const LidarStatus({
    this.points = 0,
    this.sides = 0,
    this.totalSides = 12,
    this.hint = 'ready',
  });

  factory LidarStatus.fromMap(Map<Object?, Object?> map) => LidarStatus(
    points: map['points'] as int? ?? 0,
    sides: map['sides'] as int? ?? 0,
    totalSides: map['totalSides'] as int? ?? 12,
    hint: map['hint'] as String? ?? 'ready',
  );

  final int points;

  /// How many sides of the part the camera has seen, out of [totalSides].
  final int sides;
  final int totalSides;

  /// ready, scanning, tracking, tooFast, nothingInRange or unsupported.
  final String hint;

  /// Fewer points than this cannot describe a part.
  static const int minimumPoints = 5000;

  bool get canSave => points >= minimumPoints;

  String get message => switch (hint) {
    'ready' => 'Point at the part, about 30 cm away',
    'scanning' when sides < totalSides => 'Walk slowly around the part',
    'scanning' => 'All sides seen. Add the top, then save',
    'tracking' => 'Looking for the position of the phone. Move slowly',
    'tooFast' => 'Too fast: slow down',
    'nothingInRange' => 'Nothing in range. Move closer to the part',
    'unsupported' => 'This phone has no LiDAR sensor',
    _ => '',
  };
}

class LidarView extends StatefulWidget {
  final ValueChanged<LidarStatus> onStatus;
  const LidarView({super.key, required this.onStatus});

  @override
  LidarViewState createState() => LidarViewState();
}

class LidarViewState extends State<LidarView> {
  MethodChannel? _methods;
  StreamSubscription<Object?>? _events;

  @override
  void dispose() {
    _events?.cancel();
    super.dispose();
  }

  void _onCreated(int id) {
    _methods = MethodChannel('devnut.lidar/methods_$id');
    _events = EventChannel('devnut.lidar/events_$id')
        .receiveBroadcastStream()
        .listen((event) => widget.onStatus(LidarStatus.fromMap(event as Map)));
  }

  Future<void> start() async => _methods?.invokeMethod('start');
  Future<void> stop() async => _methods?.invokeMethod('stop');
  Future<void> reset() async => _methods?.invokeMethod('reset');

  /// Write the scan to a temporary PLY file and return its path.
  Future<String> export() async {
    final path = await _methods?.invokeMethod<String>('export');
    if (path == null) throw StateError('The scanner is not ready.');
    return path;
  }

  @override
  Widget build(BuildContext context) {
    return UiKitView(
      viewType: 'devnut.lidar_view',
      onPlatformViewCreated: _onCreated,
      gestureRecognizers: const <Factory<OneSequenceGestureRecognizer>>{},
    );
  }
}
