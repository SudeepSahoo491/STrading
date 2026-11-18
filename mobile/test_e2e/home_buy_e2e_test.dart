/// End-to-end HOME and BUY against the real local stack: the API (PostgreSQL, Redis) and
/// the Firebase Auth emulator from `docker compose up -d` (D-092). A fresh account signs
/// up through the app's own sign-in controller, then the app's HOME and BUY repositories
/// read the real endpoints over HTTP and parse the real responses.
///
/// The BUY detail, reviews and report checks need at least one published listing in the
/// local database. Run: `flutter test test_e2e --concurrency=1` with the stack up (one
/// file at a time: the sign-in suite's B6 test deliberately exhausts the per-IP refresh
/// limit of the shared local API); without it the tests
/// skip, unless STRADING_REQUIRE_E2E=1 turns that into a failure. With
/// STRADING_E2E_REQUIRE_LISTINGS=1 an empty marketplace is a failure too.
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
import 'package:strading/core/providers.dart';
import 'package:strading/core/security/secure_store.dart';
import 'package:strading/features/auth/application/auth_providers.dart';
import 'package:strading/features/auth/application/session_controller.dart';
import 'package:strading/features/auth/application/sign_in_controller.dart';
import 'package:strading/features/auth/data/phone_verifier.dart';
import 'package:strading/features/buy/application/buy_providers.dart';
import 'package:strading/features/buy/data/buy_models.dart';
import 'package:strading/features/home/application/home_providers.dart';
import 'package:strading/features/home/data/home_models.dart';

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
    final session = (jsonDecode(response.body) as Map<String, Object?>)['sessionInfo']! as String;
    return _EmulatorVerification(session);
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

Future<bool> _reachable() async {
  try {
    final api = await http.get(Uri.parse('$_api/health/ready')).timeout(const Duration(seconds: 5));
    final emulator = await http.get(Uri.parse('$_emulator/')).timeout(const Duration(seconds: 5));
    return api.statusCode == 200 && emulator.statusCode < 500;
  } on Object {
    return false;
  }
}

void main() {
  late bool up;
  late ProviderContainer container;
  final store = _MemoryStore();
  final logs = <String>[];
  final national = '9${List.generate(9, (_) => Random.secure().nextInt(10)).join()}';
  final username = 'hb_${Random.secure().nextInt(1 << 30).toRadixString(36)}';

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
    final codes = await http.get(Uri.parse('$_emulator/emulator/v1/projects/$_project/verificationCodes'));
    final list = (jsonDecode(codes.body) as Map<String, Object?>)['verificationCodes']! as List<Object?>;
    final code = list.cast<Map<String, Object?>>().lastWhere((c) => c['phoneNumber'] == '+91$national')['code']!;
    await signIn.submitCode(code as String);
    expect(container.read(sessionControllerProvider), isA<SignedInSession>());
  });

  tearDownAll(() {
    if (up) container.dispose();
  });

  test('HOME: the real reward summary and empty Bought, Sold and Listed for a new account', () async {
    if (!up) return markTestSkipped('local stack not running');
    final home = container.read(homeRepositoryProvider);
    final rewards = await home.rewardSummary();
    expect(rewards.totalPurchaseRewards.amountPaise, 0);
    expect(rewards.totalPurchaseRewards.display, startsWith('₹'));
    expect((await home.orders(OrderRole.buyer, null)).items, isEmpty);
    expect((await home.orders(OrderRole.seller, null)).items, isEmpty);
    expect((await home.myListings(null)).items, isEmpty);
  });

  test('BUY: the server serves the three PDF bands and filters and sorts by itself', () async {
    if (!up) return markTestSkipped('local stack not running');
    final buy = container.read(buyRepositoryProvider);
    final first = await buy.discover(bandId: null, sort: DiscoverySort.newest, cursor: null);
    final bands = first.meta!.bands;
    expect(bands.map((b) => b.label), ['₹100–₹500', '₹500–₹1,999', '₹2,000–₹10,000']);
    for (final band in bands) {
      final page = await buy.discover(bandId: band.bandId, sort: DiscoverySort.newest, cursor: null);
      for (final item in page.items) {
        expect(item.price.amountPaise, inInclusiveRange(band.min.amountPaise, band.max.amountPaise));
      }
    }
    final ascending = await buy.discover(bandId: null, sort: DiscoverySort.priceAsc, cursor: null);
    final prices = ascending.items.map((i) => i.price.amountPaise).toList();
    expect(prices, [...prices]..sort());
    if (Platform.environment['STRADING_E2E_REQUIRE_LISTINGS'] == '1') {
      expect(first.items, isNotEmpty, reason: 'seed the local marketplace first');
    }
  });

  test('BUY: detail, reviews and the report flow on a real listing', () async {
    if (!up) return markTestSkipped('local stack not running');
    final buy = container.read(buyRepositoryProvider);
    final cards = (await buy.discover(bandId: null, sort: DiscoverySort.newest, cursor: null)).items;
    if (cards.isEmpty) return markTestSkipped('no published listing in the local database');
    final card = cards.first;

    final detail = await buy.listing(card.listingId);
    expect(detail, isA<PublicListing>());
    final listing = detail as PublicListing;
    expect(listing.price.display, card.price.display);
    expect(listing.purchaseReward.label, card.purchaseReward.label);
    expect(
      listing.rewardDisclaimer,
      'Purchase reward is a promotional platform credit. It is not an investment and does not guarantee financial return.',
    );

    final reviews = await buy.reviews(card.productId);
    expect(reviews.meta!.count, greaterThanOrEqualTo(reviews.items.length));
    for (final review in reviews.items) {
      expect(review.reviewer, contains('***'), reason: 'names are masked by the server');
    }

    // A new account has not accepted the terms (D-1 keeps the app from accepting them).
    await expectLater(
      buy.report(productId: card.productId, listingId: card.listingId, category: ReportCategory.other, reason: 'e2e'),
      throwsA(isA<ApiFailure>().having((f) => f.kind, 'kind', ApiFailureKind.termsNotAccepted)),
    );

    // Accept the documents directly, as the backend's own tests do, then report twice.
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
    final receipt = await buy.report(
      productId: card.productId,
      listingId: card.listingId,
      category: ReportCategory.misleading,
      reason: 'End-to-end report from the HOME and BUY phase.',
    );
    expect(receipt.message, 'Thank you. The report was sent for review. It does not mean the product is illegal.');
    final again = await buy.report(
      productId: card.productId,
      listingId: card.listingId,
      category: ReportCategory.misleading,
      reason: 'Repeated.',
    );
    expect(again.reportId, receipt.reportId, reason: 'a repeated report returns the same open report');
  });

  test('BUY: an unknown listing is NOT_FOUND, and nothing sensitive reached the logs', () async {
    if (!up) return markTestSkipped('local stack not running');
    await expectLater(
      container.read(buyRepositoryProvider).listing('LST-ZZZZZZZZZZZZ'),
      throwsA(isA<ApiFailure>().having((f) => f.kind, 'kind', ApiFailureKind.notFound)),
    );
    for (final line in logs) {
      expect(line, isNot(contains(national)));
      expect(line, isNot(contains(store.values['session.access_token'] ?? '<none>')));
      expect(line.toLowerCase(), isNot(contains('signature')));
    }
    expect(logs.where((l) => l.contains('POST /v1/orders')), isEmpty, reason: 'no order is ever created');
  });
}
