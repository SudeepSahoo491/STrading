import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

Iterable<File> _files(String root, bool Function(String) keep) => Directory(root)
    .listSync(recursive: true)
    .whereType<File>()
    .where((file) => keep(file.path.replaceAll(r'\', '/')));

String _sources(String root, String suffix) =>
    _files(root, (path) => path.endsWith(suffix)).map((f) => f.readAsStringSync()).join('\n');

void main() {
  group('separate from the consumer app', () {
    test('this project never depends on the consumer app', () {
      final pubspec = File('pubspec.yaml').readAsStringSync();
      expect(pubspec, isNot(contains('path:')));
      expect(pubspec, contains('name: strading_super_admin'));
      expect(_sources('lib', '.dart'), isNot(contains("package:strading/")));
      expect(_sources('lib', '.dart'), isNot(contains('../mobile')));
    });

    test('the application ID is its own', () {
      final gradle = File('android/app/build.gradle.kts').readAsStringSync();
      expect(gradle, contains('applicationId = "com.strading.superadmin"'));
      expect(gradle, isNot(contains('"com.strading.app"')));
    });

    test('the consumer project never mentions this app or its API paths', () {
      final consumer = Directory('../mobile/lib');
      final source = consumer
          .listSync(recursive: true)
          .whereType<File>()
          .where((file) => file.path.endsWith('.dart'))
          .map((file) => file.readAsStringSync())
          .join('\n');
      for (final word in ['superadmin', 'X-Staff-Session', 'strading_super_admin']) {
        expect(source.contains(word), isFalse, reason: word);
      }
      // The consumer app's only mention of the admin API is the guard that refuses it.
      expect("'/v1/admin".allMatches(source), hasLength(1));
      expect(source, contains("!path.startsWith('/v1/admin')"));
      final pubspec = File('../mobile/pubspec.yaml').readAsStringSync();
      expect(pubspec, isNot(contains('super')));
    });

    test('Keystore aliases and channels are this app\'s own', () {
      final kotlin = _sources('android/app/src/main/kotlin', '.kt');
      expect(kotlin, contains('strading_super_admin_device_v1'));
      expect(kotlin, contains('strading_super_admin_seal_v1'));
      expect(kotlin, contains('com.strading.superadmin/security'));
      expect(kotlin, isNot(contains('com.strading.app')));
    });
  });

  group('no secret or shortcut', () {
    test('no embedded credential patterns', () {
      final all = [
        _sources('lib', '.dart'),
        _sources('android/app/src', '.kt'),
        _sources('android/app/src', '.xml'),
        _sources('config', '.json'),
      ].join('\n');
      for (final pattern in [
        RegExp(r'AIza[0-9A-Za-z_-]{20,}'),
        RegExp(r'-----BEGIN [A-Z ]*PRIVATE KEY-----'),
        RegExp(r'client_secret', caseSensitive: false),
        RegExp(r'service.account', caseSensitive: false),
      ]) {
        expect(pattern.hasMatch(all), isFalse, reason: pattern.pattern);
      }
    });

    test('nothing prints or logs', () {
      final dart = _sources('lib', '.dart');
      expect(RegExp(r'\bprint\(|\bdebugPrint\(|\blog\(|developer\.').hasMatch(dart), isFalse);
      final kotlin = _sources('android/app/src/main/kotlin', '.kt');
      expect(RegExp(r'\bLog\.[a-z]\(|println\(').hasMatch(kotlin), isFalse);
    });

    test('no WebView anywhere', () {
      final pattern = RegExp(r'webview_flutter|WebView\(|android\.webkit');
      expect(pattern.hasMatch(_sources('lib', '.dart')), isFalse);
      expect(pattern.hasMatch(_sources('android/app/src', '.kt')), isFalse);
      expect(File('pubspec.yaml').readAsStringSync(), isNot(contains('webview')));
    });

    test('the manifest keeps one exported component, no backup and no cleartext', () {
      final manifest = File('android/app/src/main/AndroidManifest.xml').readAsStringSync();
      expect('android:exported="true"'.allMatches(manifest), hasLength(1));
      expect(manifest, contains('android:allowBackup="false"'));
      expect(manifest, contains('android:usesCleartextTraffic="false"'));
      expect(manifest, isNot(contains('<provider')));
      expect('<receiver'.allMatches(manifest), hasLength(1));
      expect(manifest, contains('tools:node="remove"'));
    });

    test('every screen is protected from the first frame', () {
      final activity = File(
        'android/app/src/main/kotlin/com/strading/superadmin/MainActivity.kt',
      ).readAsStringSync();
      final secure = activity.indexOf('FLAG_SECURE)');
      final create = activity.indexOf('super.onCreate');
      expect(secure, greaterThan(0));
      expect(secure, lessThan(create));
      expect(activity, isNot(contains('clearFlags')));
    });

    test('the local Google path is debug and local only', () {
      final identity = File('lib/core/identity.dart').readAsStringSync();
      expect(identity, contains('if (localGoogle && kDebugMode)'));
      final config = File('lib/core/config.dart').readAsStringSync();
      expect(config, contains("kDebugMode && environment == 'local'"));
    });

    test('no key lives here; release signing comes only from outside the repository', () {
      // D-127 item 8: the owner's keystore and its properties live outside the repository and
      // the password only in the build shell; a release build is never signed with the debug key.
      final gradle = File('android/app/build.gradle.kts').readAsStringSync();
      expect(gradle, contains('System.getenv("STRADING_SIGNING_PROPERTIES")'));
      expect(gradle, contains('System.getenv("STRADING_SIGNING_PASSWORD")'));
      expect(gradle, contains('must live outside the repository'));
      expect(gradle, isNot(contains('signingConfigs.getByName("debug")')));
      expect(gradle, isNot(matches(RegExp(r'(storePassword|keyPassword)\s*=\s*"'))));
      expect(gradle, isNot(matches(RegExp(r'storeFile\s*=\s*file\("'))));
      final keys = _files('.', (path) => RegExp(r'\.(jks|keystore|p12|pem)$').hasMatch(path));
      expect(keys, isEmpty);
    });
  });
}
