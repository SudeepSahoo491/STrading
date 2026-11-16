import 'package:flutter_test/flutter_test.dart';
import 'package:strading/core/network/api_failure.dart';
import 'package:strading/core/providers.dart';
import 'package:strading/features/auth/application/auth_providers.dart';
import 'package:strading/features/auth/application/session_controller.dart';

import 'auth_fakes.dart';

void main() {
  // Platform channels (Play Integrity, D-139) need the binding; none is mocked, as on a device without it.
  TestWidgetsFlutterBinding.ensureInitialized();

  late AuthHarness h;

  setUp(() => h = AuthHarness());
  tearDown(() => h.dispose());

  SessionState session() => h.container.read(sessionControllerProvider);

  Future<void> start() async {
    h.container.read(sessionControllerProvider);
    for (var i = 0; i < 5; i++) {
      await Future<void>.delayed(Duration.zero);
    }
  }

  group('restoring a stored session (splash)', () {
    test('no stored token: signed out without any request', () async {
      await start();
      expect(session(), isA<SignedOut>());
      expect(h.backend.requests, isEmpty);
    });

    test('refresh then me: signed in only after the server answered', () async {
      h.backend.existingAccount();
      await h.storeSession();
      await start();
      expect(session(), isA<SignedInSession>());
      final refresh = h.backend.to('/v1/auth/refresh').single;
      expect(refresh.body, contains('refresh-0'));
      expect(refresh.headers['X-Integrity-Token'], 'stub-pass');
      expect(h.backend.to('/v1/me').single.headers['Authorization'], 'Bearer access-2');
      expect(h.store.values['session.refresh_token'], 'refresh-2', reason: 'the rotated token replaces the old one');
    });

    for (final code in ['UNAUTHENTICATED', 'SESSION_REVOKED']) {
      test('$code on refresh: the session ends, tokens and caches are cleared', () async {
        h.backend.on('/v1/auth/refresh', (_) => err(401, code));
        await h.storeSession();
        await start();
        final current = session();
        expect(current, isA<SignedOut>());
        expect((current as SignedOut).notice, SignedOutNotice.sessionEnded);
        expect(h.store.values.containsKey('session.refresh_token'), isFalse);
        expect(h.store.values.containsKey('session.access_token'), isFalse);
        expect(h.cache.purges, 1);
      });
    }

    test('rate limited refresh (B6): not signed in, tokens kept for the retry', () async {
      h.backend.on('/v1/auth/refresh', (_) => err(429, 'RATE_LIMITED', extra: {'retry_after_seconds': 40}));
      await h.storeSession();
      await start();
      final current = session();
      expect(current, isA<SessionUnavailable>());
      expect((current as SessionUnavailable).failure.kind, ApiFailureKind.rateLimited);
      expect(current.failure.retryAfter, const Duration(seconds: 40));
      expect(h.store.values['session.refresh_token'], 'refresh-0');
      expect(h.backend.to('/v1/auth/refresh'), hasLength(1), reason: 'a refresh is never retried automatically');
    });

    test('offline: not signed in, tokens kept; retry resumes the session', () async {
      h.backend.offline = true;
      await h.storeSession();
      await start();
      expect(session(), isA<SessionUnavailable>());
      expect(h.store.values['session.refresh_token'], 'refresh-0');
      h.backend
        ..offline = false
        ..existingAccount();
      await h.container.read(sessionControllerProvider.notifier).restore();
      expect(session(), isA<SignedInSession>());
    });

    test('an integrity failure on refresh: integrity state and a cleared device', () async {
      h.backend.on('/v1/auth/refresh', (_) => err(403, 'INTEGRITY_CHECK_FAILED'));
      await h.storeSession();
      await start();
      expect(session(), isA<IntegrityBlocked>());
      expect(h.store.values.containsKey('session.refresh_token'), isFalse);
    });

    test('a refresh that answers but me is unavailable: not signed in', () async {
      h.backend.on('/v1/auth/refresh', (_) => ok(tokens('2')));
      await h.storeSession();
      h.backend.on('/v1/me', (_) => err(503, 'SERVICE_UNAVAILABLE'));
      await start();
      expect(session(), isA<SessionUnavailable>());
    });
  });

  group('during the session', () {
    Future<void> signedIn() async {
      h.backend.existingAccount();
      await h.storeSession();
      await start();
      expect(session(), isA<SignedInSession>());
      h.backend.requests.clear();
    }

    test('an expired access token is refreshed once and the request is sent again', () async {
      await signedIn();
      h.backend
        ..reset('/v1/me', (_) => err(401, 'UNAUTHENTICATED'))
        ..on('/v1/me', (_) => ok(user()))
        ..reset('/v1/auth/refresh', (_) => ok(tokens('3')));
      final account = await h.container.read(authRepositoryProvider).me();
      expect(account.username, 'asha');
      final me = h.backend.to('/v1/me');
      expect(me.map((r) => r.headers['Authorization']), ['Bearer access-2', 'Bearer access-3']);
      expect(h.backend.to('/v1/auth/refresh'), hasLength(1));
    });

    test('concurrent expired requests share one refresh (no reuse of the refresh token)', () async {
      await signedIn();
      var meCalls = 0;
      h.backend
        ..reset(
          '/v1/me',
          (r) => r.headers['Authorization'] == 'Bearer access-3' ? ok(user()) : err(401, 'UNAUTHENTICATED'),
        )
        ..reset('/v1/auth/refresh', (_) => ok(tokens('3')));
      final repo = h.container.read(authRepositoryProvider);
      await Future.wait([repo.me(), repo.me(), repo.me()].map((f) => f.then((_) => meCalls++)));
      expect(meCalls, 3);
      expect(h.backend.to('/v1/auth/refresh'), hasLength(1));
    });

    test('SESSION_REVOKED on any request (signed in elsewhere, revoked) ends the session', () async {
      await signedIn();
      h.backend.reset('/v1/me', (_) => err(401, 'SESSION_REVOKED'));
      await expectLater(
        h.container.read(authRepositoryProvider).me(),
        throwsA(isA<ApiFailure>().having((f) => f.kind, 'kind', ApiFailureKind.sessionRevoked)),
      );
      await Future<void>.delayed(Duration.zero);
      expect(session(), isA<SignedOut>());
      expect((session() as SignedOut).notice, SignedOutNotice.sessionEnded);
      expect(h.store.values.containsKey('session.access_token'), isFalse);
      expect(h.cache.purges, 1);
    });

    test('a refresh that fails after an expired token ends the session safely', () async {
      await signedIn();
      h.backend
        ..reset('/v1/me', (_) => err(401, 'UNAUTHENTICATED'))
        ..reset('/v1/auth/refresh', (_) => err(401, 'SESSION_REVOKED'));
      await expectLater(h.container.read(authRepositoryProvider).me(), throwsA(isA<ApiFailure>()));
      await Future<void>.delayed(Duration.zero);
      expect(session(), isA<SignedOut>());
    });

    test('a refresh that fails on the network keeps the session for a retry', () async {
      await signedIn();
      h.backend.reset('/v1/me', (_) => err(401, 'UNAUTHENTICATED'));
      h.backend.reset('/v1/auth/refresh', (_) => err(503, 'SERVICE_UNAVAILABLE'));
      await expectLater(
        h.container.read(authRepositoryProvider).me(),
        throwsA(isA<ApiFailure>().having((f) => f.kind, 'kind', ApiFailureKind.serviceUnavailable)),
      );
      expect(session(), isA<SignedInSession>());
      expect(h.store.values['session.refresh_token'], 'refresh-2');
    });

    test('sign out revokes on the server, then clears the device', () async {
      await signedIn();
      await h.container.read(sessionControllerProvider.notifier).signOut();
      await Future<void>.delayed(Duration.zero);
      expect(h.backend.to('/v1/auth/logout').single.headers['Authorization'], 'Bearer access-2');
      expect(session(), isA<SignedOut>());
      expect((session() as SignedOut).notice, SignedOutNotice.signedOut);
      expect(h.store.values.keys.where((k) => k.startsWith('session.')), isEmpty);
      expect(h.cache.purges, 1);
    });

    test('sign out offline still clears the device', () async {
      await signedIn();
      h.backend.offline = true;
      await h.container.read(sessionControllerProvider.notifier).signOut();
      await Future<void>.delayed(Duration.zero);
      expect(session(), isA<SignedOut>());
      expect(h.store.values.keys.where((k) => k.startsWith('session.')), isEmpty);
    });

    test('tokens are only in the secure store and never in logs', () async {
      await signedIn();
      expect(h.container.read(tokenStoreProvider), isNotNull);
      final all = h.logs.join('\n');
      for (final secret in ['access-0', 'refresh-0', 'access-2', 'refresh-2']) {
        expect(all, isNot(contains(secret)));
      }
    });
  });

  test('a staging build without a Play Integrity token is refused and ends at IntegrityBlocked (D-139)', () async {
    final staging = AuthHarness(environment: 'staging');
    addTearDown(staging.dispose);
    staging.backend.on('/v1/auth/refresh', (_) => err(403, 'INTEGRITY_CHECK_FAILED'));
    await staging.storeSession();
    staging.container.read(sessionControllerProvider);
    for (var i = 0; i < 5; i++) {
      await Future<void>.delayed(Duration.zero);
    }
    expect(staging.backend.to('/v1/auth/refresh').single.headers.containsKey('X-Integrity-Token'), isFalse);
    expect(staging.container.read(sessionControllerProvider), isA<IntegrityBlocked>());
  });
}
