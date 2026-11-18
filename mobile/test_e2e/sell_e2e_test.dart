/// End-to-end SELL against the real local stack: the API (PostgreSQL, Redis), the Firebase
/// Auth emulator and the storage emulator from `docker compose up -d` (D-092). A fresh
/// account signs up through the app's own sign-in controller and accepts the local
/// documents directly (as the backend's own tests do; the app cannot accept them until
/// D-1). Then the app's SELL repository, signed-URL uploader and step-up call the real
/// endpoints over HTTP and parse the real responses.
///
/// Server-side file checks need the media pipeline (`docker compose --profile media up
/// -d`); without it a version stays PROCESSING, and the tests that need READY are
/// skipped unless STRADING_E2E_REQUIRE_MEDIA=1 turns that into a failure.
///
/// Run: `flutter test test_e2e --concurrency=1` (one file at a time: the sign-in suite's
/// B6 test exhausts the shared per-IP refresh limit). Without the stack the tests skip,
/// unless STRADING_REQUIRE_E2E=1.
library;

import 'dart:convert';
import 'dart:io';
import 'dart:math';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:strading/core/config/app_config.dart';
import 'package:strading/core/files/document_picker.dart';
import 'package:strading/core/logging/app_logger.dart';
import 'package:strading/core/network/api_failure.dart';
import 'package:strading/core/network/idempotency.dart';
import 'package:strading/core/providers.dart';
import 'package:strading/core/security/secure_store.dart';
import 'package:strading/features/auth/application/auth_providers.dart';
import 'package:strading/features/auth/application/session_controller.dart';
import 'package:strading/features/auth/application/sign_in_controller.dart';
import 'package:strading/features/auth/data/phone_verifier.dart';
import 'package:strading/features/sell/application/sell_providers.dart';
import 'package:strading/features/sell/data/sell_models.dart';
import 'package:strading/features/sell/data/sell_repository.dart';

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

/// A valid 1×1 PNG.
final List<int> _png = base64Decode(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==',
);

void main() {
  late bool up;
  late ProviderContainer container;
  late Directory temp;
  final store = _MemoryStore();
  final logs = <String>[];
  final national = '9${List.generate(9, (_) => Random.secure().nextInt(10)).join()}';
  final username = 'se_${Random.secure().nextInt(1 << 30).toRadixString(36)}';
  final account = List.generate(12, (_) => Random.secure().nextInt(10)).join();
  final vpa = 'seller${Random.secure().nextInt(1 << 20)}@okaxis';
  String? productId;

  SellRepository sell() => container.read(sellRepositoryProvider);

  Future<PickedFile> pngFile() async {
    final path = '${temp.path}${Platform.pathSeparator}${newIdempotencyKey()}';
    await File(path).writeAsBytes(_png);
    return PickedFile(path: path, name: 'e2e-photo.png', sizeBytes: _png.length, contentType: 'image/png');
  }

  Future<void> stepUp() async {
    final verification = await _EmulatorVerifier().sendCode('+91$national');
    final token = await verification.confirm(await _latestCode('+91$national'));
    final until = await container.read(authRepositoryProvider).stepUp(token);
    expect(until.isAfter(DateTime.now().toUtc()), isTrue);
  }

  setUpAll(() async {
    up = await _reachable();
    if (!up) {
      if (Platform.environment['STRADING_REQUIRE_E2E'] == '1') {
        fail('The local stack is required (docker compose up -d).');
      }
      return;
    }
    temp = await Directory.systemTemp.createTemp('strading_sell_e2e');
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
    final afterPhone = container.read(signInControllerProvider);
    expect(afterPhone.error, isNull, reason: 'sign-in phone step failed');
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

  tearDownAll(() async {
    if (!up) return;
    container.dispose();
    await temp.delete(recursive: true);
  });

  test(
    'product: the declaration texts, a draft, a signed upload and the server check',
    () async {
      if (!up) return markTestSkipped('local stack not running');
      final policy = await sell().declarationPolicy();
      expect(policy.version, greaterThanOrEqualTo(1));
      expect(policy.originalText, isNotEmpty);
      expect(policy.licensedResaleText, isNotEmpty);

      final product = await sell().createProduct(
        productType: 'PHOTO',
        title: 'E2E backwaters',
        description: 'End-to-end SELL product.',
        tags: ['E2E', 'kerala'],
        action: IdempotentAction(),
      );
      productId = product.productId;
      expect(product.status, 'DRAFT');
      expect(product.moderationStatus, 'NOT_SUBMITTED');
      expect(product.tags, ['e2e', 'kerala'], reason: 'the server normalizes tags');
      expect((await sell().myProducts(null)).items.map((p) => p.productId), contains(product.productId));

      // The server refuses a type the product does not allow before any bytes move.
      await expectLater(
        sell().uploadTicket(
          productId: product.productId,
          purpose: UploadPurpose.productFile,
          fileName: 'notes.pdf',
          contentType: 'application/pdf',
          sizeBytes: 1000,
          action: IdempotentAction(),
        ),
        throwsA(isA<ApiFailure>().having((f) => f.code, 'code', 'UPLOAD_REJECTED')),
      );

      final file = await pngFile();
      final ticket = await sell().uploadTicket(
        productId: product.productId,
        purpose: UploadPurpose.productFile,
        fileName: file.name,
        contentType: file.contentType,
        sizeBytes: file.sizeBytes,
        action: IdempotentAction(),
      );
      final progress = <double>[];
      await container.read(fileUploaderProvider).put(ticket, file, onProgress: progress.add);
      expect(progress.last, 1);
      final version = await sell().addVersion(
        productId: product.productId,
        uploadId: ticket.uploadId,
        action: IdempotentAction(),
      );
      expect(version.status, 'PROCESSING');

      var current = version.status;
      // The local media pipeline (ClamAV, type and codec checks) can take minutes on a small machine.
      for (var i = 0; i < 120 && current == 'PROCESSING'; i++) {
        await Future<void>.delayed(const Duration(seconds: 2));
        current = (await sell().product(product.productId)).currentVersion!.status;
      }
      if (current == 'PROCESSING') {
        if (Platform.environment['STRADING_E2E_REQUIRE_MEDIA'] == '1') {
          fail('the media pipeline did not check the file');
        }
        return markTestSkipped('media pipeline not running (docker compose --profile media up -d)');
      }
      expect(current, 'READY');

      final rights = await sell().declare(
        productId: product.productId,
        origin: RightsOrigin.original,
        declarationVersion: policy.version,
        action: IdempotentAction(),
      );
      expect(rights.originType, 'ORIGINAL_CREATION');
      final submitted = await sell().submit(product.productId, action: IdempotentAction());
      expect(submitted.status, 'PENDING_MODERATION');
      expect(submitted.moderationStatus, 'PENDING');
    },
    timeout: const Timeout(Duration(minutes: 6)),
  );

  test('listing: no listing before moderation approves the product', () async {
    if (!up) return markTestSkipped('local stack not running');
    final id = productId;
    if (id == null) return markTestSkipped('no product from the previous test');
    await expectLater(
      sell().listingLimit(ListingSubject.original(id)),
      throwsA(isA<ApiFailure>().having((f) => f.code, 'code', 'RIGHTS_NOT_VERIFIED')),
    );
    await expectLater(
      sell().createListing(
        subject: ListingSubject.original(id),
        licence: OfferedLicence.personal,
        pricePaise: 50000,
        action: IdempotentAction(),
      ),
      throwsA(isA<ApiFailure>().having((f) => f.code, 'code', 'RIGHTS_NOT_VERIFIED')),
    );
    expect((await sell().myListings(null)).items, isEmpty);
  });

  test('destinations: step-up, masked bank and UPI, QR upload, remove and the limits', () async {
    if (!up) return markTestSkipped('local stack not running');
    expect((await sell().destinations()).items, isEmpty);
    final upiAction = IdempotentAction();
    await expectLater(
      sell().createDestination(UpiDestinationDraft(upiId: vpa), action: upiAction),
      throwsA(isA<ApiFailure>().having((f) => f.kind, 'kind', ApiFailureKind.stepUpRequired)),
    );
    await stepUp();
    final upi = await sell().createDestination(
      UpiDestinationDraft(upiId: vpa),
      action: IdempotentAction(key: upiAction.key),
    );
    expect(upi.type, 'UPI');
    expect(upi.status, 'ACTIVE');
    expect(upi.upiMasked, contains('***@okaxis'));
    expect(upi.upiMasked, isNot(contains(vpa)));

    final bank = await sell().createDestination(
      BankDestinationDraft(beneficiaryName: 'Asha Nair', accountNumber: account, ifsc: 'HDFC0001234'),
      action: IdempotentAction(),
    );
    expect(bank.accountLast4, account.substring(account.length - 4));
    expect(bank.maskedIdentifier, isNot(contains(account)));

    await expectLater(
      sell().createDestination(UpiDestinationDraft(upiId: vpa), action: IdempotentAction()),
      throwsA(isA<ApiFailure>().having((f) => f.kind, 'kind', ApiFailureKind.conflict)),
      reason: 'the same destination twice',
    );
    await expectLater(
      sell().createDestination(
        const BankDestinationDraft(beneficiaryName: 'Asha Nair', accountNumber: '12345678', ifsc: 'HDFC0001234'),
        action: IdempotentAction(),
      ),
      throwsA(isA<ApiFailure>().having((f) => f.kind, 'kind', ApiFailureKind.validation)),
    );

    final file = await pngFile();
    final qrTicket = await sell().qrUploadTicket(
      fileName: file.name,
      contentType: file.contentType,
      sizeBytes: file.sizeBytes,
      action: IdempotentAction(),
    );
    await container.read(fileUploaderProvider).put(qrTicket, file);
    final qr = await sell().createDestination(
      QrDestinationDraft(qrUploadId: qrTicket.uploadId),
      action: IdempotentAction(),
    );
    expect(qr.type, 'QR');
    expect(qr.qrStatus, anyOf('PROCESSING', 'READY'));

    final list = await sell().destinations();
    expect(
      list.items.map((d) => d.destinationId),
      containsAll([upi.destinationId, bank.destinationId, qr.destinationId]),
    );
    expect(list.maxDestinations, 5);

    final removed = await sell().removeDestination(upi.destinationId, action: IdempotentAction());
    expect(removed.status, 'REMOVED');
    expect((await sell().destinations()).items.map((d) => d.destinationId), isNot(contains(upi.destinationId)));
    await expectLater(
      sell().reactivateDestination(bank.destinationId, action: IdempotentAction()),
      throwsA(isA<ApiFailure>().having((f) => f.kind, 'kind', ApiFailureKind.conflict)),
      reason: 'only a paused destination can be re-activated',
    );
  });

  test('nothing sensitive reached the logs, and no order was ever created', () async {
    if (!up) return markTestSkipped('local stack not running');
    for (final line in logs) {
      expect(line, isNot(contains(national)));
      expect(line, isNot(contains(account)));
      expect(line, isNot(contains(vpa)));
      expect(line.toLowerCase(), isNot(contains('signature')));
      expect(line, isNot(contains(store.values['session.access_token'] ?? '<none>')));
    }
    expect(logs.where((l) => l.contains('/v1/orders')), isEmpty);
  });
}
