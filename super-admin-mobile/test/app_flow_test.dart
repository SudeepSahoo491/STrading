import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:strading_super_admin/core/api_client.dart';
import 'package:strading_super_admin/core/session.dart';
import 'package:strading_super_admin/design/theme.dart';
import 'package:strading_super_admin/features/app.dart';
import 'package:strading_super_admin/features/catalog.dart';
import 'package:strading_super_admin/features/flow_steps.dart';
import 'package:strading_super_admin/features/generic_pages.dart';
import 'package:strading_super_admin/features/recovery_page.dart';

import 'support/fakes.dart';

Future<void> pumpApp(
  WidgetTester tester,
  FakeSecurity security,
  Handler handler, {
  FakeIdentity? identity,
}) async {
  final transport = transportWith(handler);
  await tester.pumpWidget(
    SuperAdminApp(
      transport: transport,
      security: security,
      identity: identity ?? FakeIdentity(),
      session: SessionManager(transport, security),
    ),
  );
  await tester.pumpAndSettle();
}

Widget screenUnderTest(ScreenSpec spec, SessionManager session, {Map<String, String>? params}) =>
    MaterialApp(
      home: ScreenPage(spec: spec, services: AppServices(session), params: params ?? const {}),
    );

void main() {
  group('the opening screen', () {
    testWidgets('is light and branded, and honest about a slow start', (tester) async {
      await tester.pumpWidget(const MaterialApp(home: BrandSplash()));
      expect(tester.widget<Scaffold>(find.byType(Scaffold)).backgroundColor, Palette.sand);
      expect(find.byType(BrandLogo), findsOneWidget);
      AnimatedOpacity opacityOf(Type child) => tester.widget<AnimatedOpacity>(
        find.ancestor(of: find.byType(child), matching: find.byType(AnimatedOpacity)),
      );
      expect(opacityOf(LinearProgressIndicator).opacity, 0, reason: 'nothing on a quick start');
      await tester.pump(const Duration(milliseconds: 1100));
      expect(opacityOf(LinearProgressIndicator).opacity, 1);
      expect(opacityOf(Text).opacity, 0);
      await tester.pump(const Duration(seconds: 6));
      expect(opacityOf(Text).opacity, 1);
    });
  });

  group('the gate', () {
    testWidgets('a phone without a screen lock stops here', (tester) async {
      final security = FakeSecurity()..secure = false;
      await pumpApp(tester, security, (_) async => fail('no request expected'));
      expect(find.textContaining('Set a screen lock'), findsOneWidget);
      expect(security.unlockCalls, 0);
    });

    testWidgets('a failed unlock shows nothing else', (tester) async {
      final security = FakeSecurity()..unlocks = false;
      await pumpApp(tester, security, (_) async => fail('no request expected'));
      expect(find.text('Unlock'), findsOneWidget);
      expect(find.text('Super Admin sign-in'), findsNothing);
    });

    testWidgets('unlocking opens sign-in when there is no session', (tester) async {
      await pumpApp(tester, FakeSecurity(), (_) async => fail('no request expected'));
      expect(find.text('Super Admin sign-in'), findsOneWidget);
    });

    testWidgets('unlocking never revives a session the server ended', (tester) async {
      final security = FakeSecurity();
      security.sealed['session.current'] = SessionTokens.fromServer(tokenBody()).toSealed();
      await pumpApp(tester, security, (_) async => failure('SESSION_REVOKED', 401));
      expect(find.text('Super Admin sign-in'), findsOneWidget);
      expect(security.sealed, isEmpty);
    });

    testWidgets('a valid session opens the panel after a refresh', (tester) async {
      final security = FakeSecurity();
      security.sealed['session.current'] = SessionTokens.fromServer(tokenBody()).toSealed();
      await pumpApp(tester, security, (request) async {
        if (request.url.path == '/v1/admin/auth/android/refresh') {
          return envelope(tokenBody(generation: 2));
        }
        return envelope({'items': <Object>[]});
      });
      expect(find.text('Dashboard'), findsOneWidget);
    });
  });

  group('sign-in', () {
    testWidgets('walks every factor in the server\'s order and registers the key', (tester) async {
      final security = FakeSecurity();
      final paths = <String>[];
      await pumpApp(tester, security, (request) async {
        paths.add(request.url.path);
        final body = jsonDecode(request.body) as Map<String, dynamic>;
        switch (request.url.path) {
          case '/v1/admin/auth/login':
            return envelope({'flow_token': 'flow', 'next_step': 'PHONE'});
          case '/v1/admin/auth/flow/phone':
            expect(body['firebase_id_token'], 'phone-id-token-value');
            return envelope({'next_step': 'GOOGLE_PRIMARY'});
          case '/v1/admin/auth/flow/google':
            expect(body['google_id_token'], 'google-id-token-value');
            return envelope({'next_step': null});
          case '/v1/admin/auth/android/login/complete':
            expect(body['totp_code'], '123456');
            expect(body['key_proof'], 'signature-1');
            expect(body['key_security_level'], 'STRONGBOX');
            return envelope({'tokens': tokenBody(), 'session': <String, dynamic>{}});
        }
        expect(request.method, 'GET');
        return envelope({'items': <Object>[]});
      });
      await tester.enterText(find.widgetWithText(TextField, 'Username'), 'owner_admin');
      await tester.enterText(find.widgetWithText(TextField, 'Password'), 'a-password-value');
      await tester.tap(find.text('Continue'));
      await tester.pumpAndSettle();
      await tester.enterText(find.widgetWithText(TextField, 'Phone number'), '9812300001');
      await tester.tap(find.text('Send code'));
      await tester.pumpAndSettle();
      await tester.enterText(find.widgetWithText(TextField, 'Verification code'), '111111');
      await tester.tap(find.text('Verify'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Continue with Google'));
      await tester.pumpAndSettle();
      expect(find.text('Authenticator code'), findsOneWidget);
      await tester.enterText(find.widgetWithText(TextField, '6-digit code'), '123456');
      await tester.tap(find.text('Sign in'));
      await tester.pumpAndSettle();
      expect(paths, contains('/v1/admin/auth/android/login/complete'));
      expect(paths, contains('/v1/admin/dashboard'));
      expect(find.text('Dashboard'), findsOneWidget);
      expect(security.sealed.values.join(), isNot(contains('a-password-value')));
    });

    testWidgets('no factor can be skipped from the app', (tester) async {
      await pumpApp(tester, FakeSecurity(), (request) async {
        return envelope({'flow_token': 'flow', 'next_step': 'PHONE'});
      });
      await tester.enterText(find.widgetWithText(TextField, 'Username'), 'owner_admin');
      await tester.enterText(find.widgetWithText(TextField, 'Password'), 'a-password-value');
      await tester.tap(find.text('Continue'));
      await tester.pumpAndSettle();
      expect(find.text('Registered phone number'), findsOneWidget);
      expect(find.text('Authenticator code'), findsNothing);
      expect(find.text('Continue with Google'), findsNothing);
    });

    testWidgets('a revoked key is replaced with a new one', (tester) async {
      final security = FakeSecurity();
      var completes = 0;
      await pumpApp(tester, security, (request) async {
        switch (request.url.path) {
          case '/v1/admin/auth/login':
            return envelope({'flow_token': 'flow', 'next_step': 'GOOGLE_PRIMARY'});
          case '/v1/admin/auth/flow/google':
            return envelope({'next_step': null});
          case '/v1/admin/auth/android/login/complete':
            completes += 1;
            return completes == 1
                ? failure('ADMIN_DEVICE_REVOKED', 409)
                : envelope({'tokens': tokenBody(), 'session': <String, dynamic>{}});
        }
        return envelope({'items': <Object>[]});
      });
      await tester.enterText(find.widgetWithText(TextField, 'Username'), 'owner_admin');
      await tester.enterText(find.widgetWithText(TextField, 'Password'), 'a-password-value');
      await tester.tap(find.text('Continue'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Continue with Google'));
      await tester.pumpAndSettle();
      await tester.enterText(find.widgetWithText(TextField, '6-digit code'), '123456');
      await tester.tap(find.text('Sign in'));
      await tester.pumpAndSettle();
      expect(security.keyDeletes, 1);
      expect(completes, 2);
    });
  });

  test('a server failure never shows its request reference', () {
    const failure = ApiFailure(403, 'FORBIDDEN', 'Not allowed.', requestId: 'REQ-123');
    expect(friendly(failure), 'Not allowed.');
  });

  testWidgets('a lost authenticator ends with the new key, not another Gmail form', (tester) async {
    final paths = <String>[];
    final transport = transportWith((request) async {
      paths.add(request.url.path);
      return switch (request.url.path) {
        '/v1/admin/recovery' => envelope({
          'flow_token': 'flow-2',
          'next_step': 'GOOGLE_SECONDARY',
          'expires_at': '2099-01-01T00:00:00Z',
        }, status: 201),
        '/v1/admin/auth/flow/google' => envelope({
          'next_step': 'TOTP_ENROLMENT',
          'completed_steps': ['PHONE', 'GOOGLE_PRIMARY', 'GOOGLE_SECONDARY'],
          'expires_at': '2099-01-01T00:00:00Z',
        }),
        '/v1/admin/auth/flow/authenticator' => envelope({
          'otpauth_uri': 'otpauth://totp/x',
          'secret': 'NEWSETUPKEY234567',
        }),
        _ => envelope(null),
      };
    });
    await tester.pumpWidget(
      MaterialApp(
        home: RecoveryPage(
          transport: transport,
          identity: FakeIdentity(),
          security: FakeSecurity(),
        ),
      ),
    );
    await tester.pumpAndSettle();
    await tester.tap(find.text('Forgot password'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Lost authenticator').last);
    await tester.pumpAndSettle();
    await tester.tap(find.text('Continue'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Continue with Google'));
    await tester.pumpAndSettle();
    expect(paths, contains('/v1/admin/auth/flow/authenticator'));
    expect(find.text('NEWSETUPKEY234567'), findsOneWidget);
    expect(find.widgetWithText(TextField, '6-digit code'), findsOneWidget);
    expect(find.text('Continue with Google'), findsNothing);
    expect(find.text('Request recovery'), findsOneWidget);
  });

  testWidgets('a forgotten password offers two ways, each ending with the authenticator (D-120)', (
    tester,
  ) async {
    final bodies = <String, Map<String, dynamic>>{};
    final transport = transportWith((request) async {
      bodies[request.url.path] = jsonDecode(request.body) as Map<String, dynamic>;
      return switch (request.url.path) {
        '/v1/admin/recovery' => envelope({
          'flow_token': 'flow-1',
          'next_step': 'PHONE',
          'expires_at': '2099-01-01T00:00:00Z',
        }, status: 201),
        '/v1/admin/auth/flow/phone' => envelope({
          'next_step': 'AUTHENTICATOR',
          'completed_steps': ['PHONE'],
          'expires_at': '2099-01-01T00:00:00Z',
        }),
        _ => envelope({
          'next_step': null,
          'completed_steps': ['PHONE', 'AUTHENTICATOR'],
          'expires_at': '2099-01-01T00:00:00Z',
        }),
      };
    });
    await tester.pumpWidget(
      MaterialApp(
        home: RecoveryPage(
          transport: transport,
          identity: FakeIdentity(),
          security: FakeSecurity(),
        ),
      ),
    );
    await tester.pumpAndSettle();
    expect(find.text('Phone number and authenticator code'), findsOneWidget);
    expect(find.text('Gmail and authenticator code'), findsOneWidget);
    await tester.tap(find.text('Continue'));
    await tester.pumpAndSettle();
    expect(bodies['/v1/admin/recovery'], {'operation': 'RESET_PASSWORD', 'method': 'PHONE'});
    await tester.enterText(find.widgetWithText(TextField, 'Phone number'), '9812300001');
    await tester.tap(find.text('Send code'));
    await tester.pumpAndSettle();
    await tester.enterText(find.widgetWithText(TextField, 'Verification code'), '111111');
    await tester.tap(find.text('Verify'));
    await tester.pumpAndSettle();
    expect(find.text('Authenticator code'), findsOneWidget);
    await tester.enterText(find.widgetWithText(TextField, '6-digit code'), '123456');
    await tester.tap(find.text('Verify'));
    await tester.pumpAndSettle();
    expect(bodies['/v1/admin/auth/flow/authenticator-code'], {
      'flow_token': 'flow-1',
      'totp_code': '123456',
    });
    expect(find.widgetWithText(TextField, 'New password'), findsOneWidget);
  });

  group('recovery token', () {
    final future = DateTime.now().add(const Duration(days: 2));
    PendingRecovery pending(DateTime closes) =>
        PendingRecovery('ARC-AAAAAAAAAAAA', 'completion-token', 'RESET_PASSWORD', future, closes);

    test('is removed once its window has closed', () async {
      final security = FakeSecurity();
      final past = DateTime.now().subtract(const Duration(hours: 1));
      await security.put('recovery.pending', pending(past).toSealed());
      expect(await loadPendingRecovery(security), isNull);
      expect(security.sealed, isEmpty);
    });

    test('a damaged record is removed', () async {
      final security = FakeSecurity();
      await security.put('recovery.pending', 'not json');
      expect(await loadPendingRecovery(security), isNull);
      expect(security.sealed, isEmpty);
    });

    testWidgets('is deleted after completion and never shown', (tester) async {
      final security = FakeSecurity();
      await security.put('recovery.pending', pending(future).toSealed());
      await tester.pumpWidget(
        MaterialApp(
          home: RecoveryPage(
            transport: transportWith((request) async {
              expect((jsonDecode(request.body) as Map)['completion_token'], 'completion-token');
              return envelope({'operation': 'RESET_PASSWORD'});
            }),
            identity: FakeIdentity(),
            security: security,
          ),
        ),
      );
      await tester.pumpAndSettle();
      expect(find.textContaining('completion-token'), findsNothing);
      await tester.tap(find.text('Complete recovery'));
      await tester.pumpAndSettle();
      expect(security.sealed, isEmpty);
      expect(find.textContaining('Sign in with your new details'), findsOneWidget);
    });
  });

  group('screens', () {
    late FakeSecurity security;
    setUp(() => security = FakeSecurity());

    Future<SessionManager> signedIn(Handler handler) async {
      final session = SessionManager(transportWith(handler), security);
      await session.adopt(SessionTokens.fromServer(tokenBody()));
      return session;
    }

    testWidgets('an empty queue says so', (tester) async {
      final session = await signedIn((_) async => envelope({'items': <Object>[]}));
      await tester.pumpWidget(screenUnderTest(screenById('reports'), session));
      await tester.pumpAndSettle();
      expect(find.text('No reports match this view.'), findsOneWidget);
    });

    testWidgets('a forbidden answer is not an error page', (tester) async {
      final session = await signedIn((_) async => failure('FORBIDDEN', 403));
      await tester.pumpWidget(screenUnderTest(screenById('reports'), session));
      await tester.pumpAndSettle();
      expect(find.text('You are not allowed to see this.'), findsOneWidget);
    });

    testWidgets('offline shows a retry and no data', (tester) async {
      final session = await signedIn((_) async => throw http.ClientException('offline'));
      await tester.pumpWidget(screenUnderTest(screenById('reports'), session));
      await tester.pumpAndSettle();
      expect(find.textContaining('offline'), findsOneWidget);
      expect(find.text('Try again'), findsOneWidget);
    });

    testWidgets('pages use the server cursor', (tester) async {
      final seen = <String>[];
      final session = await signedIn((request) async {
        seen.add(request.url.query);
        return request.url.query.contains('cursor')
            ? envelope({'items': <Object>[], 'next_cursor': null})
            : envelope({
                'items': [
                  {'report_id': 'RPT-1', 'status': 'OPEN'},
                ],
                'next_cursor': 'next-page',
              });
      });
      await tester.pumpWidget(screenUnderTest(screenById('reports'), session));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Load more'));
      await tester.pumpAndSettle();
      expect(seen.last, contains('cursor=next-page'));
    });

    testWidgets('user text is plain text', (tester) async {
      final session = await signedIn(
        (_) async => envelope({
          'items': [
            {'review_id': '<script>alert(1)</script>', 'status': 'OPEN'},
          ],
        }),
      );
      await tester.pumpWidget(screenUnderTest(screenById('reviews'), session));
      await tester.pumpAndSettle();
      expect(find.text('<script>alert(1)</script>'), findsOneWidget);
    });

    testWidgets('an action sends one idempotency key and needs its reason', (tester) async {
      final bodies = <http.Request>[];
      final session = await signedIn((request) async {
        if (request.method == 'POST') {
          bodies.add(request);
          return envelope({'ok': true});
        }
        return envelope({'order_id': 'ORD-1', 'status': 'VERIFYING'});
      });
      await tester.pumpWidget(
        screenUnderTest(screenById('order'), session, params: {'order_id': 'ORD-1'}),
      );
      await tester.pumpAndSettle();
      await tester.tap(find.text('Actions'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Open review (a party asked)'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Submit'));
      await tester.pumpAndSettle();
      expect(bodies, isEmpty);
      expect(find.text('Enter reason.'), findsOneWidget);
      await tester.enterText(find.widgetWithText(TextField, 'Reason'), 'The buyer asked.');
      await tester.tap(find.text('Submit'));
      await tester.pumpAndSettle();
      expect(bodies, isEmpty);
      await tester.tap(find.text('Confirm'));
      await tester.pumpAndSettle();
      expect(bodies.single.url.path, '/v1/admin/orders/ORD-1/open-review');
      expect(bodies.single.headers['Idempotency-Key'], isNotEmpty);
    });

    testWidgets('a password change ends this session', (tester) async {
      var ended = 0;
      final session = await signedIn((request) async {
        return request.method == 'POST'
            ? envelope({'sessions_revoked': 1})
            : envelope({'items': <Object>[]});
      });
      session.onEnded = () => ended += 1;
      await tester.pumpWidget(screenUnderTest(screenById('account'), session));
      await tester.pumpAndSettle();
      await tester.binding.setSurfaceSize(const Size(800, 3000));
      addTearDown(() => tester.binding.setSurfaceSize(null));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Change password'));
      await tester.pumpAndSettle();
      await tester.enterText(find.widgetWithText(TextField, 'New password'), 'new-long-password-1');
      await tester.tap(find.text('Submit'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Confirm'));
      await tester.pumpAndSettle();
      expect(ended, 1);
      expect(session.signedIn, isFalse);
      expect(security.sealed, isEmpty);
    });
  });
}
