import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:strading/core/config/app_config.dart';
import 'package:strading/core/files/document_picker.dart';
import 'package:strading/core/files/file_uploader.dart';
import 'package:strading/core/logging/app_logger.dart';
import 'package:strading/core/network/api_failure.dart';
import 'package:strading/design/design.dart';
import 'package:strading/features/auth/data/auth_models.dart';
import 'package:strading/features/sell/application/sell_providers.dart';
import 'package:strading/features/sell/application/upload_flow.dart';
import 'package:strading/features/sell/data/sell_models.dart';
import 'package:strading/features/sell/data/sell_repository.dart';
import 'package:strading/features/sell/presentation/sell_widgets.dart';

import '../auth/auth_fakes.dart';
import 'sell_fakes.dart';

void main() {
  final config = AppConfig.create(environment: 'local', apiBaseUrl: 'http://10.0.2.2:8000');

  group('signed upload (FileUploader)', () {
    late Directory dir;
    late PickedFile file;
    final logs = <String>[];

    setUp(() async {
      logs.clear();
      dir = await Directory.systemTemp.createTemp('strading_upload_test');
      final path = '${dir.path}${Platform.pathSeparator}picked';
      await File(path).writeAsBytes(List<int>.generate(200 * 1024, (i) => i % 251));
      file = PickedFile(path: path, name: 'photo.png', sizeBytes: 200 * 1024, contentType: 'image/png');
    });
    tearDown(() => dir.delete(recursive: true));

    UploadTicket ticketFor(String url) => UploadTicket.fromJson({...ticket(), 'signed_put_url': url});

    test('PUTs every byte with exactly the ticket headers and reports progress', () async {
      late http.Request seen;
      final uploader = FileUploader(
        httpClient: MockClient((request) async {
          seen = request;
          return http.Response('', 200);
        }),
        config: config,
        logger: AppLogger(sink: logs.add, enabled: true),
      );
      final progress = <double>[];
      await uploader.put(ticketFor(signedUrl), file, onProgress: progress.add);
      expect(seen.method, 'PUT');
      expect(seen.url.toString(), signedUrl);
      expect(seen.headers['Content-Type'], 'image/png');
      expect(seen.headers['x-goog-content-length-range'], '0,2048');
      expect(seen.headers.containsKey('Authorization'), isFalse, reason: 'the bearer token never goes to storage');
      expect(seen.bodyBytes, await File(file.path).readAsBytes());
      expect(progress.last, 1);
      expect(progress, orderedEquals([...progress]..sort()));
      for (final line in logs) {
        expect(line, isNot(contains('Signature')));
        expect(line, isNot(contains('deadbeef')));
        expect(line, isNot(contains('127.0.0.1:4443')));
      }
    });

    test('a refused PUT, a broken connection and a disallowed URL fail closed', () async {
      FileUploader with_(MockClientHandler handler) =>
          FileUploader(httpClient: MockClient(handler), config: config, logger: AppLogger(enabled: false));
      await expectLater(
        with_((_) async => http.Response('', 403)).put(ticketFor(signedUrl), file),
        throwsA(isA<UploadFailure>().having((f) => f.kind, 'kind', UploadFailureKind.refused)),
      );
      await expectLater(
        with_((_) async => throw const SocketException('down')).put(ticketFor(signedUrl), file),
        throwsA(isA<UploadFailure>().having((f) => f.kind, 'kind', UploadFailureKind.network)),
      );
      await expectLater(
        with_((_) async => http.Response('', 200)).put(ticketFor('http://evil.example/q?sig=1'), file),
        throwsA(isA<UploadFailure>().having((f) => f.kind, 'kind', UploadFailureKind.blocked)),
      );
    });

    test('a cancelled upload stops', () async {
      final cancellation = UploadCancellation()..cancel();
      final uploader = FileUploader(
        httpClient: MockClient((request) async => http.Response('', 200)),
        config: config,
        logger: AppLogger(enabled: false),
      );
      await expectLater(
        uploader.put(ticketFor(signedUrl), file, cancellation: cancellation),
        throwsA(isA<UploadFailure>().having((f) => f.kind, 'kind', UploadFailureKind.cancelled)),
      );
    });

    test('the ticket never prints its signed URL', () {
      expect(ticketFor(signedUrl).toString(), isNot(contains('Signature')));
      expect(file.toString(), isNot(contains(dir.path)));
    });
  });

  group('upload flow', () {
    test('a server rejection reason becomes plain words; internals never show', () {
      expect(
        UploadText.rejection('TYPE_NOT_ALLOWED'),
        "This file type isn't accepted here. Choose a file of an accepted type.",
      );
      expect(
        UploadText.rejection('EXTENSION_MISMATCH'),
        "The file's content doesn't match its name or type. Choose another file.",
      );
      expect(
        UploadText.rejection('SIZE_EXCEEDED'),
        'The file is larger than the limit for this type. Choose a smaller file.',
      );
      for (final reason in ['EXECUTABLE_CONTENT', 'POLYGLOT', 'ARCHIVE_UNSAFE', 'MALWARE_DETECTED']) {
        expect(UploadText.rejection(reason), "This file can't be accepted for safety reasons");
      }
      expect(UploadText.rejection('CORRUPT'), 'The file is damaged');
      expect(UploadText.rejection('MISSING_OBJECT'), "The upload didn't arrive. Try again");
      expect(UploadText.rejection('PROCESSING_FAILED'), 'Processing failed. Try again');
    });

    test('a network failure keeps the ticket; the retry PUTs again without a new grant', () async {
      final picker = FakeDocumentPicker()..results.add(photoFile);
      final uploader = FakeUploader()..outcomes.add(UploadFailureKind.network);
      var grants = 0;
      final flow = UploadFlow(
        picker: picker,
        uploader: uploader,
        mimeTypes: const ['image/png'],
        maxBytes: 4096,
        clock: () => DateTime.utc(2026, 10, 11, 12),
        issueTicket: (file, action) async {
          grants++;
          return UploadTicket.fromJson(ticket());
        },
      );
      expect(await flow.pickAndUpload(), isNull);
      expect(flow.state, EvidenceState.failed);
      expect(await flow.retry(), uploadS);
      expect(grants, 1);
      expect(uploader.puts, hasLength(2));
      expect(flow.state, EvidenceState.processing);
      expect(flow.statusText, 'Checking file. This can take up to a minute.');
      flow.serverStatus('READY');
      expect(flow.statusText, 'Ready');
      flow.dispose();
      expect(picker.discarded, [photoFile], reason: 'the private copy is deleted');
    });

    test('a file over the limit is refused before anything is sent', () async {
      final picker = FakeDocumentPicker()..results.add(const DocumentPickFailure(DocumentPickFailureKind.tooLarge));
      final flow = UploadFlow(
        picker: picker,
        uploader: FakeUploader(),
        mimeTypes: const ['image/png'],
        maxBytes: 4096,
        issueTicket: (file, action) async => fail('no grant for a refused file'),
      );
      expect(await flow.pickAndUpload(), isNull);
      expect(flow.state, EvidenceState.rejected);
      expect(flow.statusText, UploadText.tooLarge);
    });
  });

  group('models read only contract fields', () {
    test('a destination is masked by the server and the app never rebuilds a full number', () {
      final destination = PaymentDestination.fromJson(bank());
      expect(destination.maskedIdentifier, 'Account •••• 4321 · HDFC0001234');
      expect(PaymentDestination.fromJson(upi()).maskedIdentifier, 'as***@okaxis');
      final list = DestinationList.fromJson(destinations([bank(), upi()], max: 2));
      expect(list.atLimit, isTrue);
    });

    test('a missing required field is a protocol failure, never a default', () {
      final broken = Map<String, Object?>.of(limit(max: 300000, maxDisplay: '₹3,000'))..remove('max_allowed');
      expect(() => ListingLimit.fromJson(broken), throwsA(isA<ApiFailure>()));
      expect(() => DestinationList.fromJson({'items': <Object?>[]}), throwsA(isA<ApiFailure>()));
      expect(() => SellerListing.fromJson({...sellerListing(), 'status': null}), throwsA(isA<ApiFailure>()));
    });

    test('draft bodies carry exactly the fields of their type and never print them', () {
      const bankDraft = BankDestinationDraft(
        beneficiaryName: 'Asha Nair',
        accountNumber: '123456784321',
        ifsc: 'HDFC0001234',
      );
      expect(bankDraft.toJson().keys, ['type', 'beneficiary_name', 'account_number', 'ifsc']);
      expect(bankDraft.toString(), isNot(contains('1234567')));
      expect(const UpiDestinationDraft(upiId: 'a@b').toJson(), {'type': 'UPI', 'upi_vpa': 'a@b'});
      expect(const QrDestinationDraft(qrUploadId: uploadS).toJson(), {'type': 'QR', 'qr_upload_id': uploadS});
      expect(
        jsonEncode(const ListingSubject.original(productS).toJson()),
        '{"listing_type":"ORIGINAL","product_id":"$productS"}',
      );
    });

    test('the two V1 licence codes of the contract (D-051)', () {
      expect(OfferedLicence.values.map((l) => l.code), ['PERSONAL_NO_RESALE', 'PERSONAL_RESALE']);
    });
  });

  group('selling capability (server values only)', () {
    Account account({String status = 'ACTIVE', bool sell = true, bool create = true, bool terms = false}) =>
        Account.fromJson({
          ...user(
            status: status,
            terms: terms
                ? [
                    {'document_type': 'SELLER_TERMS', 'version': 's-1'},
                  ]
                : const [],
          ),
          'capabilities': {'can_buy': true, 'can_sell': sell, 'can_create': create},
        });

    test('restricted, missing terms and unavailable are told apart', () {
      expect(sellBlockFor(account()), SellBlock.none);
      expect(sellBlockFor(account(status: 'FROZEN')), SellBlock.restricted);
      expect(sellBlockFor(account(sell: false, terms: true)), SellBlock.termsRequired);
      expect(sellBlockFor(account(sell: false)), SellBlock.unavailable);
      expect(sellBlockFor(account(create: false), create: true), SellBlock.unavailable);
      expect(sellBlockFor(null), SellBlock.unavailable);
    });
  });

  group('one idempotency key per action', () {
    test('kept across a retryable failure and a step-up; new after a final answer', () {
      final key = ActionKey();
      final first = key.next().key;
      key.settle(const ApiFailure(kind: ApiFailureKind.network));
      expect(key.next().key, first);
      key.settle(const ApiFailure(kind: ApiFailureKind.stepUpRequired, statusCode: 403));
      expect(key.next().key, first);
      key.settle(const ApiFailure(kind: ApiFailureKind.business, code: 'PRICE_LIMIT_EXCEEDED'));
      expect(key.next().key, isNot(first));
    });

    test('price failures read the server limits', () {
      expect(
        SellText.price(
          const ApiFailure(
            kind: ApiFailureKind.business,
            code: 'PRICE_LIMIT_EXCEEDED',
            extra: {
              'max_allowed': {'amount_paise': 300000, 'display': '₹3,000'},
            },
          ),
        ),
        'Price exceeds your maximum of ₹3,000',
      );
      expect(
        SellText.price(
          const ApiFailure(
            kind: ApiFailureKind.business,
            code: 'PRICE_BELOW_MINIMUM',
            extra: {
              'min_allowed': {'amount_paise': 10100, 'display': '₹101'},
            },
          ),
        ),
        'The minimum price is ₹101',
      );
    });
  });
}
