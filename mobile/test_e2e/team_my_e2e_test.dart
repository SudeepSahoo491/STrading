/// End-to-end TEAM and MY against the real local stack: the API (PostgreSQL, Redis) and
/// the Firebase Auth emulator from `docker compose up -d` (D-092). A fresh account signs
/// up through the app's own sign-in controller and accepts the local documents directly
/// (as the backend's own tests do; the app cannot accept them until D-1). Then the app's
/// TEAM and MY repositories call the real endpoints over HTTP and parse the real
/// responses with the same strict models the screens use.
///
/// Run: `flutter test test_e2e/team_my_e2e_test.dart`. Without the stack the tests skip,
/// unless STRADING_REQUIRE_E2E=1.
library;

import 'dart:convert';
import 'dart:io';
import 'dart:math';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:strading/core/config/app_config.dart';
import 'package:strading/core/logging/app_logger.dart';
import 'package:strading/core/network/api_failure.dart';
import 'package:strading/core/network/idempotency.dart';
import 'package:strading/core/providers.dart';
import 'package:strading/core/security/secure_store.dart';
import 'package:strading/features/auth/application/auth_providers.dart';
import 'package:strading/features/auth/application/session_controller.dart';
import 'package:strading/features/auth/application/sign_in_controller.dart';
import 'package:strading/features/auth/data/phone_verifier.dart';
import 'package:strading/features/home/data/home_models.dart';
import 'package:strading/features/my/application/my_providers.dart';
import 'package:strading/features/my/data/my_models.dart';
import 'package:strading/features/my/data/my_repository.dart';
import 'package:strading/features/team/application/team_providers.dart';
import 'package:strading/features/team/data/team_models.dart';
import 'package:strading/features/team/data/team_repository.dart';

import 'fixture_accounts.dart';

const _api = 'http://127.0.0.1:8000';
const _emulator = 'http://127.0.0.1:9099';
const _project = 'demo-strading';

class _MemoryStore implements SecureKeyValueStore {
  final Map<String, String> values = {};

  @override
  Future<void> delete(String key) async => values.remove(key);

  @override
  Future<void> deleteAll() async => values.clear();

  @override
  Future<String?> read(String key) async => values[key];

  @override
  Future<void> write(String key, String value) async => values[key] = value;
}

class _EmulatorVerifier implements PhoneVerifier {
  @override
  Future<PhoneVerification> sendCode(String phoneE164, {PhoneVerification? resendOf}) async {
    final response = await http.post(
      Uri.parse('$_emulator/identitytoolkit.googleapis.com/v1/accounts:sendVerificationCode?key=demo-api-key'),
      headers: {'content-type': 'application/json'},
      body: jsonEncode({'phoneNumber': phoneE164}),
    );
    return _EmulatorVerification((jsonDecode(response.body) as Map<String, Object?>)['sessionInfo']! as String);
  }
}

class _EmulatorVerification implements PhoneVerification {
  _EmulatorVerification(this.session);

  final String session;

  @override
  Future<String> confirm(String code) async {
    final response = await http.post(
      Uri.parse('$_emulator/identitytoolkit.googleapis.com/v1/accounts:signInWithPhoneNumber?key=demo-api-key'),
      headers: {'content-type': 'application/json'},
      body: jsonEncode({'sessionInfo': session, 'code': code}),
    );
    if (response.statusCode != 200) throw const PhoneVerificationFailure(PhoneVerificationFailureKind.invalidCode);
    return (jsonDecode(response.body) as Map<String, Object?>)['idToken']! as String;
  }
}

Future<String> _latestCode(String phoneE164) async {
  final codes = await http.get(Uri.parse('$_emulator/emulator/v1/projects/$_project/verificationCodes'));
  final list = (jsonDecode(codes.body) as Map<String, Object?>)['verificationCodes']! as List<Object?>;
  return list.cast<Map<String, Object?>>().lastWhere((c) => c['phoneNumber'] == phoneE164)['code']! as String;
}

Future<bool> _reachable() async {
  try {
    final api = await http.get(Uri.parse('$_api/health/ready')).timeout(const Duration(seconds: 5));
    final emulator = await http.get(Uri.parse('$_emulator/')).timeout(const Duration(seconds: 5));
    return api.statusCode == 200 && emulator.statusCode < 500;
  } on Object {
    return false;
  }
}

Matcher _failure(ApiFailureKind kind) => throwsA(isA<ApiFailure>().having((f) => f.kind, 'kind', kind));

void main() {
  late bool up;
  late ProviderContainer container;
  final store = _MemoryStore();
  final logs = <String>[];
  final national = '9${List.generate(9, (_) => Random.secure().nextInt(10)).join()}';
  final username = 'tm_${Random.secure().nextInt(1 << 30).toRadixString(36)}';

  TeamRepository team() => container.read(teamRepositoryProvider);
  MyRepository my() => container.read(myRepositoryProvider);

  setUpAll(() async {
    up = await _reachable();
    if (!up) {
      if (Platform.environment['STRADING_REQUIRE_E2E'] == '1') {
        fail('The local stack is required (docker compose up -d).');
      }
      return;
    }
    container = ProviderContainer(
      overrides: [
        appConfigProvider.overrideWithValue(
          AppConfig.create(environment: 'local', apiBaseUrl: _api, firebaseAuthEmulator: '127.0.0.1:9099'),
        ),
        httpClientProvider.overrideWithValue(http.Client()),
        loggerProvider.overrideWithValue(AppLogger(sink: logs.add, enabled: true)),
        secureStoreProvider.overrideWithValue(store),
        phoneVerifierProvider.overrideWithValue(_EmulatorVerifier()),
        sessionGuardProvider.overrideWith((ref) => ref.watch(sessionManagerProvider)),
      ],
    );
    container.read(sessionControllerProvider);
    for (var i = 0; i < 200 && container.read(sessionControllerProvider) is SessionChecking; i++) {
      await Future<void>.delayed(const Duration(milliseconds: 20));
    }
    await createFixtureAccount(
      api: _api,
      emulator: _emulator,
      project: _project,
      national: national,
      username: username,
    );
    final signIn = container.read(signInControllerProvider.notifier);
    await signIn.submitPhone(national);
    expect(container.read(signInControllerProvider).error, isNull, reason: 'sign-in phone step failed');
    await signIn.submitCode(await _latestCode('+91$national'));
    final session = container.read(sessionControllerProvider) as SignedInSession;
    for (final document in session.account.termsRequired) {
      final accepted = await http.post(
        Uri.parse('$_api/v1/consents'),
        headers: {
          'content-type': 'application/json',
          'authorization': 'Bearer ${store.values['session.access_token']}',
        },
        body: jsonEncode({'document_type': document.documentType, 'version': document.version}),
      );
      expect(accepted.statusCode, 200, reason: accepted.body);
    }
  });

  tearDownAll(() {
    if (up) container.dispose();
  });

  test('TEAM: the code, the dashboard, Level A and B, commission history and milestones parse strictly', () async {
    if (!up) return markTestSkipped('local stack not running');
    final t = await team().team();
    expect(t.referral.code, isNotEmpty);
    expect(t.referral.status, ReferralCodeStatus.active);
    expect(t.referral.shareLink, isNull, reason: 'no referral domain is configured locally (D-6)');
    expect(t.dashboard.totalDirectReferrals, 0);
    expect(t.dashboard.commissionTotal.amountPaise, 0);
    expect(t.dashboard.label, isNotNull);
    expect((await team().levelA(null)).items, isEmpty);
    final levelB = await team().levelB(null);
    expect(levelB.items, isEmpty);
    expect(levelB.meta!.totalCount, 0);
    expect((await team().commissions(null)).items, isEmpty);

    final boxes = await team().milestones();
    expect(boxes.completedReferrals, 0);
    expect(boxes.milestones.map((m) => m.requiredReferrals), [50, 80, 150]);
    expect(boxes.milestones.map((m) => m.reward.display), ['₹3,500', '₹6,000', '₹10,000']);
    expect(boxes.milestones.every((m) => m.status == MilestoneStatus.locked), isTrue);
    // The server refuses a box that has not opened; the app shows its answer.
    await expectLater(team().claimMilestone('A', action: IdempotentAction()), _failure(ApiFailureKind.conflict));
  });

  test('MY: rewards, the bonus, behaviour, help and histories parse strictly', () async {
    if (!up) return markTestSkipped('local stack not running');
    final rewards = await my().rewards();
    expect(rewards.total.totalReward.amountPaise, 0);
    expect(rewards.label, isNotNull);
    final history = await my().rewardHistory(null);
    expect(history.items, isEmpty);
    // The first-1000 bonus is claimed with the final terms document (D-075) while slots remain.
    final bonus = history.meta!.bonus;
    if (bonus != null) expect(bonus.state, BonusState.usable);

    final behaviour = await my().behaviour();
    expect(behaviour.display, '10.0 / 10');
    expect(behaviour.restricted, isFalse);
    expect(behaviour.openCases, isEmpty);
    expect((await my().behaviourHistory(null)).items, isEmpty);
    await expectLater(my().requestHelp(), _failure(ApiFailureKind.conflict));

    expect((await my().orders(OrderRole.buyer, null)).items, isEmpty);
    expect((await my().orders(OrderRole.seller, null)).items, isEmpty);
  });

  test('Balance Record: every documented tab and chip answers for itself', () async {
    if (!up) return markTestSkipped('local stack not running');
    for (final side in RecordSide.values) {
      for (final chip in side.chips) {
        final page = await my().balanceRecord(side, chip, null);
        expect(page.meta!.remainingLabel, 'Remaining selling capacity');
        expect(page.meta!.label, isNotNull);
        for (final event in page.items) {
          if (!page.meta!.remainingShown) expect(event.remaining, isNull);
        }
      }
    }
  });

  test('sessions: the current one listed; an unknown one answers not found; log out ends the session', () async {
    if (!up) return markTestSkipped('local stack not running');
    final sessions = await my().sessions();
    expect(sessions.where((s) => s.current), hasLength(1));
    expect(sessions.single.platform, isNotEmpty);
    await expectLater(my().revokeSession('SES-ZZZZZZZZZZZZ'), _failure(ApiFailureKind.notFound));

    await container.read(sessionControllerProvider.notifier).signOut();
    expect(store.values.keys.where((k) => k.startsWith('session.')), isEmpty);
    // Nothing secret was logged on the way.
    expect(logs.join('\n'), isNot(contains(national)));
    expect(logs.join('\n'), isNot(contains('Bearer')));
  });
}
