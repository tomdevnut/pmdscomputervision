import 'package:cloud_firestore/cloud_firestore.dart';
import 'package:firebase_auth/firebase_auth.dart';
import 'package:firebase_core/firebase_core.dart';
import 'package:firebase_storage/firebase_storage.dart';

import 'firebase_options.dart';

/// `flutter run --dart-define=USE_EMULATORS=true` works on the local Firebase
/// emulators, with a made-up project that cannot reach the real one.
const bool _useEmulators = bool.fromEnvironment('USE_EMULATORS');
const String _host = String.fromEnvironment(
  'EMULATOR_HOST',
  defaultValue: 'localhost',
);

/// Address of an HTTP Cloud Function, such as `new-user`.
Uri functionUri(String name) => _useEmulators
    ? Uri.parse(
        'http://$_host:5001/demo-cadmatch/europe-west3/'
        '${name.replaceAll('-', '_')}',
      )
    : Uri.parse('https://$name-5ja5umnfkq-ey.a.run.app');

Future<void> initializeFirebase() async {
  final options = DefaultFirebaseOptions.currentPlatform;
  if (!_useEmulators) {
    await Firebase.initializeApp(options: options);
    return;
  }
  await Firebase.initializeApp(
    options: options.copyWith(
      projectId: 'demo-cadmatch',
      storageBucket: 'demo-cadmatch.firebasestorage.app',
    ),
  );
  await FirebaseAuth.instance.useAuthEmulator(_host, 9099);
  FirebaseFirestore.instance.useFirestoreEmulator(_host, 8080);
  await FirebaseStorage.instance.useStorageEmulator(_host, 9199);
}
