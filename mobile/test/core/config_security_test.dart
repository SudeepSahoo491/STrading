import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:strading/core/config/app_config.dart';
import 'package:strading/core/logging/app_logger.dart';
import 'package:strading/core/network/connectivity.dart';
import 'package:strading/core/network/pinning.dart';
import 'package:strading/core/security/integrity.dart';
import 'package:strading/core/security/platform_security.dart';
import 'package:strading/core/security/secure_store.dart';
import 'package:strading/core/security/token_store.dart';

class _FakeCache implements ProtectedContentCache {
  int purges = 0;

  @override
  Future<void> purgeAll() async => purges++;
}

const _twoPins = PinningPolicy(trustedCertificateAssets: ['assets/pins/primary.pem', 'assets/pins/backup.pem']);

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('the real Firebase project (D-127)', () {
    const project = {
      'apiKey': 'public-api-key',
      'appId': '1:14537563512:android:9b61bf4a32897f5ca83c8d',
      'projectId': 'strading-dev-uniqueid',
      'senderId': '14537563512',
    };
    const api = 'https://api-14537563512.asia-south1.run.app';

    test('a DEV build takes all four public settings', () {
      final config = AppConfig.create(environment: 'dev', apiBaseUrl: api, firebaseProject: project);
      expect(config.firebaseProject?.appId, '1:14537563512:android:9b61bf4a32897f5ca83c8d');
      expect(config.firebaseProject?.projectId, 'strading-dev-uniqueid');
      expect(config.firebaseAuthEmulator, isNull);
    });

    test('partial or malformed settings are refused', () {
      for (final broken in [
        {...project, 'senderId': ''},
        {...project, 'appId': '1:1:ios:abc'},
        {...project, 'projectId': 'Bad Project'},
      ]) {
        expect(
          () => AppConfig.create(environment: 'dev', apiBaseUrl: api, firebaseProject: broken),
          throwsA(isA<ConfigurationError>()),
        );
      }
    });

    test('the emulator and a real project are never mixed', () {
      expect(
        () => AppConfig.create(
          environment: 'dev',
          apiBaseUrl: api,
          firebaseAuthEmulator: '127.0.0.1:9099',
          firebaseProject: project,
        ),
        throwsA(isA<ConfigurationError>()),
      );
    });
  });

  group('configuration fails closed', () {
    test('local development may use cleartext to the emulator host', () {
      final config = AppConfig.create(environment: 'local', apiBaseUrl: 'http://10.0.2.2:8000');
      expect(config.environment, AppEnvironment.local);
      expect(config.apiBaseUri.host, '10.0.2.2');
    });

    test('unknown or missing environments are refused', () {
      expect(
        () => AppConfig.create(environment: '', apiBaseUrl: 'https://api.example.test'),
        throwsA(isA<ConfigurationError>()),
      );
      expect(
        () => AppConfig.create(environment: 'production', apiBaseUrl: 'https://api.example.test'),
        throwsA(isA<ConfigurationError>()),
      );
    });

    test('cleartext is refused outside local/test and to non-local hosts', () {
      expect(
        () => AppConfig.create(environment: 'dev', apiBaseUrl: 'http://10.0.2.2:8000'),
        throwsA(isA<ConfigurationError>()),
      );
      expect(
        () => AppConfig.create(environment: 'local', apiBaseUrl: 'http://api.example.test'),
        throwsA(isA<ConfigurationError>()),
      );
    });

    test('URLs with credentials, queries or admin hosts are refused', () {
      expect(
        () => AppConfig.create(environment: 'dev', apiBaseUrl: 'https://u:p@api.example.test'),
        throwsA(isA<ConfigurationError>()),
      );
      expect(
        () => AppConfig.create(environment: 'dev', apiBaseUrl: 'https://api.example.test?x=1'),
        throwsA(isA<ConfigurationError>()),
      );
      expect(
        () => AppConfig.create(environment: 'dev', apiBaseUrl: 'https://admin-api.example.test'),
        throwsA(isA<ConfigurationError>()),
      );
    });

    test('staging and production need a primary and a backup pin', () {
      expect(
        () => AppConfig.create(environment: 'prod', apiBaseUrl: 'https://api.example.test'),
        throwsA(isA<ConfigurationError>()),
      );
      expect(
        () => AppConfig.create(
          environment: 'staging',
          apiBaseUrl: 'https://api.example.test',
          pinning: const PinningPolicy(trustedCertificateAssets: ['assets/pins/primary.pem']),
        ),
        throwsA(isA<ConfigurationError>()),
      );
      final pinned = AppConfig.create(
        environment: 'prod',
        apiBaseUrl: 'https://api.example.test',
        pinning: const PinningPolicy(trustedCertificateAssets: ['assets/pins/primary.pem', 'assets/pins/backup.pem']),
        cloudProjectNumber: '1059947366395',
      );
      expect(pinned.pinning.enabled, isTrue);
    });

    test('this build ships no pins', () {
      expect(PinningPolicy.none.enabled, isFalse);
    });
  });

  group('integrity (D-139: Play Integrity in staging and prod, stub only in local/test/dev)', () {
    AppConfig configFor(String env, {String projectNumber = ''}) => AppConfig.create(
      environment: env,
      apiBaseUrl: env == 'local' || env == 'test' ? 'http://127.0.0.1:8000' : 'https://api.example.in',
      pinning: env == 'staging' || env == 'prod' ? _twoPins : PinningPolicy.none,
      cloudProjectNumber: projectNumber,
    );

    test('the stub exists only in local, test and dev', () async {
      for (final env in ['local', 'test', 'dev']) {
        final provider = integrityProviderFor(configFor(env), logger: AppLogger());
        expect(await provider.tokenFor(requestBinding: 'hash'), 'stub-pass');
      }
      for (final env in [AppEnvironment.staging, AppEnvironment.prod]) {
        expect(() => StubIntegrityProvider(env), throwsStateError);
      }
    });

    test('staging and prod use Play Integrity and need the Cloud project number', () {
      for (final env in ['staging', 'prod']) {
        expect(() => configFor(env), throwsA(isA<ConfigurationError>()));
        final config = configFor(env, projectNumber: '1059947366395');
        expect(config.cloudProjectNumber, 1059947366395);
        expect(integrityProviderFor(config, logger: AppLogger()), isA<PlayIntegrityProvider>());
      }
      expect(() => configFor('dev', projectNumber: 'abc'), throwsA(isA<ConfigurationError>()));
      expect(configFor('dev').cloudProjectNumber, isNull);
    });
  });

  group('secure storage', () {
    setUp(() => FlutterSecureStorage.setMockInitialValues({}));

    test('tokens round-trip through the Keystore-backed store and are cleared', () async {
      final tokens = TokenStore(KeystoreSecureStore());
      await tokens.save(const SessionTokens(accessToken: 'a-token', refreshToken: 'r-token'));
      expect(await tokens.accessToken(), 'a-token');
      expect(await tokens.refreshToken(), 'r-token');
      await tokens.clear();
      expect(await tokens.accessToken(), isNull);
      expect(await tokens.refreshToken(), isNull);
    });

    test('session cleanup clears tokens and purges protected caches', () async {
      final tokens = TokenStore(KeystoreSecureStore());
      final cache = _FakeCache();
      await tokens.save(const SessionTokens(accessToken: 'a', refreshToken: 'r'));
      await SessionCleanup(tokens: tokens, caches: [cache]).run();
      expect(await tokens.accessToken(), isNull);
      expect(cache.purges, 1);
    });

    test('tokens never print', () {
      expect(
        const SessionTokens(accessToken: 'a-token', refreshToken: 'r-token').toString(),
        isNot(contains('token-')),
      );
    });
  });

  group('logging redaction', () {
    test('secrets and personal data are masked', () {
      final out = AppLogger.redact(
        'Authorization: Bearer eyJhbGciOi.eyJzdWIi.c2ln phone +919812345678 account 5021 0000 4417 2391 '
        'utr=412345678901 mail sudeep@example.com refresh_token=abc123',
      );
      expect(out, isNot(contains('eyJhbGciOi')));
      expect(out, isNot(contains('9812345678')));
      expect(out, contains('••••5678'));
      expect(out, isNot(contains('5021 0000')));
      expect(out, isNot(contains('412345678901')));
      expect(out, isNot(contains('sudeep@example.com')));
      expect(out, contains('refresh_token=[redacted]'));
    });

    test('a disabled logger writes nothing', () {
      final lines = <String>[];
      AppLogger(sink: lines.add, enabled: false).error('anything');
      expect(lines, isEmpty);
    });
  });

  group('offline detection', () {
    test('reports move the status between online and offline', () {
      final container = ProviderContainer();
      addTearDown(container.dispose);
      expect(container.read(connectivityProvider), ConnectivityStatus.unknown);
      container.read(connectivityProvider.notifier).reportUnreachable();
      expect(container.read(connectivityProvider), ConnectivityStatus.offline);
      container.read(connectivityProvider.notifier).reportReachable();
      expect(container.read(connectivityProvider), ConnectivityStatus.online);
    });
  });

  group('screen protection', () {
    const channel = MethodChannel(PlatformSecurity.channelName);
    final calls = <MethodCall>[];

    setUp(() {
      calls.clear();
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(channel, (call) async {
        calls.add(call);
        return null;
      });
    });

    tearDown(
      () => TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(channel, null),
    );

    testWidgets('FLAG_SECURE stays on while any protected screen is visible', (tester) async {
      final security = PlatformSecurity();
      Widget screens({required bool outer, required bool inner}) => Directionality(
        textDirection: TextDirection.ltr,
        child: outer
            ? SecureScreen(
                security: security,
                child: inner ? SecureScreen(security: security, child: const SizedBox()) : const SizedBox(),
              )
            : const SizedBox(),
      );

      await tester.pumpWidget(screens(outer: true, inner: true));
      expect(calls.map((c) => c.arguments), [
        {'enabled': true},
      ]);
      await tester.pumpWidget(screens(outer: true, inner: false));
      expect(calls.length, 1, reason: 'the outer screen still needs protection');
      await tester.pumpWidget(screens(outer: false, inner: false));
      expect(calls.last.arguments, {'enabled': false});
      expect(security.secureHolders, 0);
    });

    test('sensitive copy sends the value to the platform', () async {
      await PlatformSecurity().copySensitive('5021000044172391');
      expect(calls.single.method, 'copySensitive');
      expect(calls.single.arguments, {'text': '5021000044172391'});
    });
  });
}
