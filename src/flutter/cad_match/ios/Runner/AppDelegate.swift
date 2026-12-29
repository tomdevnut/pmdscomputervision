import Flutter
import UIKit

@main
@objc class AppDelegate: FlutterAppDelegate, FlutterImplicitEngineDelegate {
  override func application(
    _ application: UIApplication,
    didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]?
  ) -> Bool {
    return super.application(application, didFinishLaunchingWithOptions: launchOptions)
  }

  func didInitializeImplicitFlutterEngine(_ engineBridge: FlutterImplicitEngineBridge) {
    let registry = engineBridge.pluginRegistry
    GeneratedPluginRegistrant.register(with: registry)

    if let registrar = registry.registrar(forPlugin: "ply-view-plugin") {
      registrar.register(PlyViewFactory(messenger: registrar.messenger()), withId: "ply_viewer")
    }
    if let registrar = registry.registrar(forPlugin: "devnut-lidar-plugin") {
      registrar.register(
        LidarViewFactory(messenger: registrar.messenger()), withId: "devnut.lidar_view")
    }
    if let registrar = registry.registrar(forPlugin: "devnut-capture-plugin") {
      ObjectCapturePlugin.register(messenger: registrar.messenger())
    }
  }
}

/// iOS 27 closes apps that do not use scenes. Named in Info.plist.
class SceneDelegate: FlutterSceneDelegate {}
