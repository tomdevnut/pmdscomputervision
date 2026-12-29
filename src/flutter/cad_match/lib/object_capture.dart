import 'package:flutter/services.dart';

/// Guided photo capture, available from iOS 17 on phones with LiDAR.
class ObjectCapture {
  const ObjectCapture._();

  static const _channel = MethodChannel('devnut.capture');

  static Future<bool> isSupported() async {
    try {
      return await _channel.invokeMethod<bool>('isSupported') ?? false;
    } on MissingPluginException {
      return false;
    }
  }

  /// Path of the finished PLY model, or null if the user cancelled.
  static Future<String?> capture() => _channel.invokeMethod<String>('capture');
}
