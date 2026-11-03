import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:strading/app/app.dart';
import 'package:strading/app/routes.dart';
import 'package:strading/core/network/api_failure.dart';
import 'package:strading/design/design.dart';
import 'package:strading/features/auth/application/auth_route_guard.dart';
import 'package:strading/features/auth/application/session_controller.dart';
import 'package:strading/features/auth/application/sign_in_controller.dart';
import 'package:strading/features/auth/data/auth_models.dart';
import 'package:strading/features/auth/data/phone_verifier.dart';
import 'package:strading/features/auth/presentation/session_pages.dart';

import 'auth_fakes.dart';

Account _account({String status = 'ACTIVE', List<Map<String, String>> terms = const []}) =>
    Account.fromJson(user(status: status, terms: terms));

void main() {
  group('routing follows the session state', () {
    test('every state has exactly one screen; tabs only for a confirmed session', () {
      expect(authRedirect(const SessionChecking(), Routes.home), Routes.splash);
      expect(authRedirect(const SignedOut(), Routes.my), Routes.signIn);
      expect(authRedirect(const SignedOut(), Routes.signIn), isNull);
      expect(
        authRedirect(const SessionUnavailable(ApiFailure(kind: ApiFailureKind.network)), Routes.home),
        Routes.sessionUnavailable,
      );
      expect(authRedirect(const IntegrityBlocked(), Routes.home), Routes.integrity);
      expect(authRedirect(SignedInSession(_account()), Routes.signIn), Routes.home);
      expect(authRedirect(SignedInSession(_account()), Routes.buy), isNull);
      expect(authRedirect(SignedInSession(_account()), Routes.messageBox), isNull);
    });

    test('terms gate first, then the status interstitial once', () {
      final both = _account(
        status: 'FROZEN',
        terms: [
          {'document_type': 'TERMS', 'version': '1'},
        ],
      );
      expect(authRedirect(SignedInSession(both), Routes.home), Routes.terms);
      expect(authRedirect(SignedInSession(both, restrictionSeen: true), Routes.home), Routes.terms);
      expect(authRedirect(SignedInSession(both), '${Routes.terms}/TERMS'), isNull, reason: 'the reader stays open');
      expect(authRedirect(SignedInSession(_account(status: 'ACTIVE')), Routes.restricted), Routes.home);
    });
  });

  group('screens', () {
    late AuthHarness h;

    setUp(() => h = AuthHarness());
    tearDown(() => h.dispose());

    Future<void> pumpApp(WidgetTester tester, {double textScale = 1, bool reducedMotion = false}) async {
      tester.view.physicalSize = const Size(390, 844);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      await tester.pumpWidget(
        UncontrolledProviderScope(
          container: h.container,
          child: MediaQuery(
            data: MediaQueryData(
              size: const Size(390, 844),
              textScaler: TextScaler.linear(textScale),
              disableAnimations: reducedMotion,
            ),
            child: const StradingRoot(),
          ),
        ),
      );
      await tester.pump();
      await tester.pump();
    }

    testWidgets('the splash is announced once (found on the device)', (tester) async {
      final handle = tester.ensureSemantics();
      await tester.pumpWidget(
        UncontrolledProviderScope(
          container: h.container,
          child: MaterialApp(theme: StradingTheme.light(), home: const SplashPage()),
        ),
      );
      expect(find.bySemanticsLabel('STrading, checking your session'), findsOneWidget);
      expect(find.bySemanticsLabel(RegExp(r'session\s+STrading')), findsNothing);
      await tester.pump(const Duration(seconds: 2));
      handle.dispose();
    });

    testWidgets('the opening screen is light, branded and honest about a slow start', (tester) async {
      await tester.pumpWidget(
        UncontrolledProviderScope(
          container: h.container,
          child: MaterialApp(theme: StradingTheme.light(), home: const SplashPage()),
        ),
      );
      final scaffold = tester.widget<Scaffold>(find.byType(Scaffold));
      expect(scaffold.backgroundColor, AppColors.light.background);
      expect(find.byType(StBrandLogo), findsOneWidget);
      expect(find.byType(LinearProgressIndicator), findsNothing, reason: 'no spinner on a quick start');
      await tester.pump(const Duration(milliseconds: 1100));
      expect(find.byType(LinearProgressIndicator), findsOneWidget);
      final note = find.ancestor(of: find.text('Taking longer than usual'), matching: find.byType(AnimatedOpacity));
      expect(tester.widget<AnimatedOpacity>(note).opacity, 0);
      await tester.pump(const Duration(seconds: 6));
      expect(tester.widget<AnimatedOpacity>(note).opacity, 1);
    });

    testWidgets('signed out: phone entry with the wordmark, +91 and Send OTP', (tester) async {
      await pumpApp(tester);
      await tester.pumpAndSettle();
      expect(find.byType(StWordmark), findsOneWidget);
      expect(find.text('Sign in with your phone'), findsOneWidget);
      expect(find.text('+91'), findsOneWidget, reason: 'the prefix is visible while the field is empty');
      expect(find.text('Send OTP'), findsOneWidget);
    });

    testWidgets('an invalid number shows the inline error', (tester) async {
      await pumpApp(tester);
      await tester.enterText(find.byType(TextField), '12345');
      await tester.tap(find.text('Send OTP'));
      await tester.pump();
      expect(find.text(SignInText.invalidPhone), findsOneWidget);
    });

    testWidgets('rate limited: countdown text and a disabled Send OTP', (tester) async {
      h.backend.on('/v1/auth/start', (_) => err(429, 'RATE_LIMITED', extra: {'retry_after_seconds': 120}));
      await pumpApp(tester);
      await tester.enterText(find.byType(TextField), '9876543210');
      await tester.tap(find.text('Send OTP'));
      await tester.pump();
      await tester.pump();
      expect(find.text('Too many attempts, try again in 2 min'), findsOneWidget);
      final button = tester.widget<StButton>(find.widgetWithText(StButton, 'Send OTP'));
      expect(button.onPressed, isNull);
      await tester.pump(const Duration(seconds: 1));
    });

    testWidgets('the code step shows only the last four digits and a resend timer', (tester) async {
      h.backend.existingAccount();
      await pumpApp(tester);
      await tester.enterText(find.byType(TextField), '9876543210');
      await tester.tap(find.text('Send OTP'));
      await tester.pumpAndSettle();
      expect(find.text('Enter the code'), findsOneWidget);
      expect(find.text('Sent to XXXXXX3210'), findsOneWidget);
      expect(find.textContaining('9876543210'), findsNothing);
      expect(find.textContaining('Resend code in'), findsOneWidget);
      await tester.pump(const Duration(seconds: 1));
    });

    testWidgets('a resent code starts with an empty code field (found on the device)', (tester) async {
      h.backend.existingAccount();
      await pumpApp(tester);
      await tester.enterText(find.byType(TextField), '9876543210');
      await tester.tap(find.text('Send OTP'));
      await tester.pumpAndSettle();
      h.verifier.confirmFailure = PhoneVerificationFailureKind.invalidCode;
      await tester.enterText(find.byType(TextField), '111111');
      await tester.pumpAndSettle();
      expect(find.text(SignInText.wrongCode), findsOneWidget);
      h.advance(SignInController.resendDelay);
      await tester.pump(const Duration(seconds: 1));
      await tester.tap(find.text('Resend code'));
      await tester.pumpAndSettle();
      expect(tester.widget<TextField>(find.byType(TextField)).controller!.text, isEmpty);
      expect(find.text('1'), findsNothing, reason: 'the old digits are gone');
      expect(find.text(SignInText.wrongCode), findsNothing);
      final verify = tester.widget<StButton>(find.widgetWithText(StButton, 'Verify'));
      expect(verify.onPressed, isNull, reason: 'nothing to verify until the new code is typed');
    });

    testWidgets('a full sign-in reaches the tabs', (tester) async {
      h.backend.existingAccount();
      await pumpApp(tester);
      await tester.enterText(find.byType(TextField), '9876543210');
      await tester.tap(find.text('Send OTP'));
      await tester.pumpAndSettle();
      await tester.enterText(find.byType(TextField), '482913');
      await tester.pumpAndSettle();
      expect(find.byType(StNavBar), findsOneWidget);
      expect(h.container.read(sessionControllerProvider), isA<SignedInSession>());
    });

    testWidgets('the terms gate lists the documents and never accepts them (D-1)', (tester) async {
      h.backend.existingAccount(
        account: user(
          terms: [
            {'document_type': 'TERMS', 'version': '1'},
            {'document_type': 'BEHAVIOUR_RULES', 'version': '2'},
          ],
        ),
      );
      await h.storeSession();
      await pumpApp(tester);
      await tester.pumpAndSettle();
      expect(find.text('Before you continue'), findsOneWidget);
      expect(find.text('Terms & Conditions'), findsOneWidget);
      expect(find.text('Behaviour rules'), findsWidgets);
      expect(find.text('Read now'), findsNWidgets(2));
      final accept = tester.widget<StButton>(find.widgetWithText(StButton, 'Accept & Continue'));
      expect(accept.onPressed, isNull);
      expect(h.backend.to('/v1/consents'), isEmpty);
      expect(find.text('Not now'), findsNothing, reason: 'acceptance is required (owner, D-109)');
      expect(find.byType(StNavBar), findsNothing);
    });

    testWidgets('a restricted account sees the status interstitial once', (tester) async {
      h.backend.existingAccount(account: user(status: 'FROZEN'));
      await h.storeSession();
      await pumpApp(tester);
      await tester.pumpAndSettle();
      expect(find.text('Your account is restricted'), findsOneWidget);
      expect(find.text('Frozen'), findsOneWidget);
      expect(find.textContaining('banned'), findsNothing);
      expect(find.textContaining('permanent'), findsNothing);
      await tester.tap(find.text('Continue'));
      await tester.pumpAndSettle();
      expect(find.byType(StNavBar), findsOneWidget);
    });

    testWidgets('offline at start: the offline state, then Try again resumes', (tester) async {
      h.backend.offline = true;
      await h.storeSession();
      await pumpApp(tester);
      await tester.pumpAndSettle();
      expect(find.text("You're offline"), findsOneWidget);
      h.backend
        ..offline = false
        ..existingAccount();
      await tester.tap(find.text('Try again'));
      await tester.pumpAndSettle();
      expect(find.byType(StNavBar), findsOneWidget);
    });

    testWidgets('integrity failure: the device-verification screen', (tester) async {
      h.backend.on('/v1/auth/refresh', (_) => err(403, 'INTEGRITY_CHECK_FAILED'));
      await h.storeSession();
      await pumpApp(tester);
      await tester.pumpAndSettle();
      expect(find.text("This device can't be verified"), findsOneWidget);
      await tester.tap(find.text('Try again'));
      await tester.pumpAndSettle();
      expect(find.text('Sign in with your phone'), findsOneWidget);
    });

    testWidgets('session ended: back to sign-in with a neutral "Please sign in again"', (tester) async {
      h.backend.on('/v1/auth/refresh', (_) => err(401, 'SESSION_REVOKED'));
      await h.storeSession();
      await pumpApp(tester);
      await tester.pumpAndSettle();
      expect(find.text('Sign in with your phone'), findsOneWidget);
      expect(find.text('Please sign in again'), findsOneWidget);
    });

    testWidgets('log out from MY returns to sign-in', (tester) async {
      h.backend.existingAccount();
      await h.storeSession();
      await pumpApp(tester);
      await tester.pumpAndSettle();
      GoRouter.of(tester.element(find.byType(StNavBar))).go(Routes.my);
      await tester.pumpAndSettle();
      await tester.scrollUntilVisible(find.text('Log out'), 300, scrollable: find.byType(Scrollable).first);
      await tester.tap(find.text('Log out'));
      await tester.pumpAndSettle();
      // The confirmation dialog (screen spec §8.17).
      await tester.tap(find.text('Log out').last);
      await tester.pumpAndSettle();
      expect(find.text('Sign in with your phone'), findsOneWidget);
      expect(find.text('You signed out'), findsOneWidget);
      expect(h.store.values.keys.where((k) => k.startsWith('session.')), isEmpty);
    });

    testWidgets('phone entry meets tap-target, label and contrast guidelines', (tester) async {
      final handle = tester.ensureSemantics();
      await pumpApp(tester);
      await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
      await expectLater(tester, meetsGuideline(labeledTapTargetGuideline));
      await expectLater(tester, meetsGuideline(textContrastGuideline));
      handle.dispose();
    });

    testWidgets('sign-in screens survive 200 % text and reduced motion', (tester) async {
      h.backend.existingAccount();
      await pumpApp(tester, textScale: 2, reducedMotion: true);
      expect(tester.takeException(), isNull);
      await tester.enterText(find.byType(TextField), '9876543210');
      await tester.tap(find.text('Send OTP'));
      await tester.pump();
      await tester.pump();
      expect(find.text('Enter the code'), findsOneWidget, reason: 'no transition under reduced motion');
      expect(tester.takeException(), isNull);
    });
  });
}
