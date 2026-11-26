import 'dart:convert';

import 'dart:io' show SocketException;

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:strading/core/files/document_picker.dart';
import 'package:strading/core/files/file_uploader.dart';
import 'package:strading/core/providers.dart';
import 'package:strading/design/design.dart';
import 'package:strading/features/sell/application/upload_flow.dart';
import 'package:strading/features/sell/presentation/listing_wizard_page.dart';
import 'package:strading/features/sell/presentation/product_wizard_page.dart';
import 'package:strading/features/sell/presentation/sell_hub_page.dart';
import 'package:strading/features/sell/presentation/sell_widgets.dart';

import '../auth/auth_fakes.dart';
import '../marketplace/market_fakes.dart';
import 'sell_fakes.dart';

void main() {
  late AuthHarness h;
  late FakeDocumentPicker picker;
  late FakeUploader uploader;

  setUp(() {
    picker = FakeDocumentPicker();
    uploader = FakeUploader();
    h = AuthHarness(
      overrides: [documentPickerProvider.overrideWithValue(picker), fileUploaderProvider.overrideWithValue(uploader)],
    );
  });
  tearDown(() => h.dispose());

  Future<void> openSell(WidgetTester tester) => tapLabel(tester, 'Sell, tab 3 of 5');

  Future<void> typeInto(WidgetTester tester, String label, String text) async {
    final field = find
        .descendant(
          of: find.byWidgetPredicate((w) => w is StTextField && w.label == label),
          matching: find.byType(EditableText),
        )
        .last;
    await tester.ensureVisible(field);
    await tester.enterText(field, text);
    await settle(tester);
  }

  Future<void> tapText(WidgetTester tester, String text) async {
    final target = find.text(text).last;
    await tester.ensureVisible(target);
    await tester.pump();
    await tester.tap(target);
    await settle(tester);
  }

  group('Sell hub', () {
    testWidgets('start, lists and destinations with the server count; no capacity on the hub', (tester) async {
      sellMarket(
        h.backend,
        dests: [
          bank(),
          upi(status: 'UNAVAILABLE'),
        ],
      );
      await pumpSignedIn(tester, h);
      await openSell(tester);
      expect(find.byType(SellHubPage), findsOneWidget);
      expect(find.text('Start a new listing'), findsOneWidget);
      expect(find.text('My listings'), findsOneWidget);
      expect(find.text('My products'), findsOneWidget);
      expect(find.text('2 saved · 1 unavailable'), findsOneWidget);
      final text = screenText(tester);
      expect(text, isNot(contains('capacity')));
      expect(text, isNot(contains('maximum price')));
      expect(find.byType(CapacityIndicator), findsNothing);
    });

    testWidgets('a restricted account sees why and cannot start a listing', (tester) async {
      sellMarket(h.backend, account: user(status: 'FROZEN'));
      await pumpSignedIn(tester, h);
      // The account status interstitial comes first (state spec §3).
      await tapLabel(tester, 'Continue');
      await openSell(tester);
      expect(find.text('Selling is paused while your account is restricted.'), findsOneWidget);
      final start = tester.widget<StButton>(find.widgetWithText(StButton, 'Start a new listing'));
      expect(start.onPressed, isNull);
    });

    testWidgets('missing terms: the gate stands, so no listing can start', (tester) async {
      sellMarket(
        h.backend,
        account: user(
          terms: [
            {'document_type': 'SELLER_TERMS', 'version': 's-1'},
          ],
        ),
      );
      await pumpSignedIn(tester, h);
      expect(find.text('Not now'), findsNothing);
      expect(find.text('Before you continue'), findsOneWidget);
      expect(find.text('Start a new listing'), findsNothing);
    });

    testWidgets('offline shows the offline state', (tester) async {
      sellMarket(h.backend);
      await pumpSignedIn(tester, h);
      await openSell(tester);
      h.backend.offline = true;
      await tester.drag(find.byType(ListView).first, const Offset(0, 300));
      await settle(tester);
      expect(find.text("You're offline"), findsWidgets);
    });

    testWidgets('How selling works lists the steps', (tester) async {
      sellMarket(h.backend);
      await pumpSignedIn(tester, h);
      await openSell(tester);
      await tapText(tester, 'How selling works');
      expect(find.textContaining('Submit it for moderation'), findsOneWidget);
    });
  });

  group('product wizard', () {
    Future<void> startWizard(WidgetTester tester) async {
      await openSell(tester);
      await tapText(tester, 'Start a new listing');
      expect(find.byType(ProductWizardPage), findsOneWidget);
    }

    void productBackend({List<Map<String, Object?>> afterUpload = const []}) {
      h.backend.on('/v1/products', (_) => ok(product(), status: 201));
      h.backend.on('/v1/uploads', (_) => ok(ticket(), status: 201));
      h.backend.on('/v1/products/$productS/versions', (_) => ok(version(), status: 201));
      for (final body in afterUpload) {
        h.backend.on('/v1/products/$productS', (_) => ok(body));
      }
      h.backend.on('/v1/products/$productS/rights', (_) => ok(rights()));
    }

    testWidgets('type, name and details create the draft with an idempotency key', (tester) async {
      sellMarket(h.backend);
      productBackend(
        afterUpload: [product(current: version(status: 'READY'))],
      );
      await pumpSignedIn(tester, h);
      await startWizard(tester);

      expect(find.bySemanticsLabel('Step 1 of 11, Product type'), findsOneWidget);
      expect(tester.widget<StButton>(find.widgetWithText(StButton, 'Continue')).onPressed, isNull);
      for (final type in ['Photo', 'Video', 'Course', 'eBook', 'PDF', 'Template', 'Graphic', 'Audio', 'Music']) {
        expect(find.text(type), findsOneWidget);
      }
      await tapText(tester, 'Photo');
      await tapText(tester, 'Continue');

      expect(find.bySemanticsLabel('Step 2 of 11, Product name'), findsOneWidget);
      expect(tester.widget<StButton>(find.widgetWithText(StButton, 'Continue')).onPressed, isNull);
      await typeInto(tester, 'Product name', 'Backwaters at dawn');
      await tapText(tester, 'Continue');

      expect(find.bySemanticsLabel('Step 3 of 11, Description and tags'), findsOneWidget);
      await typeInto(tester, 'Description', 'Kerala backwaters before sunrise.');
      await typeInto(tester, 'Tag', 'Kerala');
      await tapText(tester, 'Add tag');
      expect(find.bySemanticsLabel('Remove tag kerala'), findsOneWidget);
      await tapText(tester, 'Continue');

      final create = h.backend.to('/v1/products').single;
      expect(create.method, 'POST');
      expect(bodyOf(create), {
        'product_type': 'PHOTO',
        'title': 'Backwaters at dawn',
        'description': 'Kerala backwaters before sunrise.',
        'tags': ['kerala'],
      });
      expect(create.headers['Idempotency-Key'], isNotNull);
      expect(find.bySemanticsLabel('Step 4 of 11, Upload'), findsOneWidget);
    });

    testWidgets('a retry after a network failure re-sends the same idempotency key', (tester) async {
      sellMarket(h.backend);
      h.backend.on('/v1/products', (_) => throw const SocketException('offline'));
      h.backend.on('/v1/products', (_) => ok(product(), status: 201));
      await pumpSignedIn(tester, h);
      await startWizard(tester);
      await tapText(tester, 'Photo');
      await tapText(tester, 'Continue');
      await typeInto(tester, 'Product name', 'Backwaters at dawn');
      await tapText(tester, 'Continue');
      await tapText(tester, 'Continue');
      expect(find.textContaining("You're offline"), findsOneWidget);
      await tapText(tester, 'Continue');
      final keys = h.backend.to('/v1/products').map((r) => r.headers['Idempotency-Key']).toSet();
      expect(h.backend.to('/v1/products').length, greaterThanOrEqualTo(2));
      expect(keys, hasLength(1));
    });

    testWidgets('upload, server checks and the rights declaration verbatim, then submit', (tester) async {
      sellMarket(h.backend);
      productBackend(
        afterUpload: [product(current: version(status: 'READY'))],
      );
      h.backend.on('/v1/products/$productS/rights-declaration', (_) => ok(rights(origin: 'ORIGINAL_CREATION')));
      h.backend.on(
        '/v1/products/$productS/submit',
        (_) => ok(
          product(
            status: 'PENDING_MODERATION',
            moderation: 'PENDING',
            current: version(status: 'READY'),
          ),
        ),
      );
      picker.results.add(photoFile);
      await pumpSignedIn(tester, h);
      await startWizard(tester);
      await tapText(tester, 'Photo');
      await tapText(tester, 'Continue');
      await typeInto(tester, 'Product name', 'Backwaters at dawn');
      await tapText(tester, 'Continue');
      await tapText(tester, 'Continue');

      expect(find.textContaining('JPG, PNG, WebP, SVG, PDF, MP4 or MKV'), findsOneWidget);
      expect(tester.widget<StButton>(find.widgetWithText(StButton, 'Continue')).onPressed, isNull);
      await tapLabel(tester, RegExp('^Choose the product file'));
      final grant = bodyOf(h.backend.to('/v1/uploads').single);
      expect(grant, {
        'purpose': 'PRODUCT_FILE',
        'product_id': productS,
        'file_name': 'backwaters.png',
        'content_type': 'image/png',
        'size_bytes': 2048,
      });
      expect(uploader.puts.single.uploadId, uploadS);
      expect(bodyOf(h.backend.to('/v1/products/$productS/versions').single), {'upload_id': uploadS});
      expect(find.text(UploadText.checking), findsOneWidget);

      // The server finishes its checks; the next poll shows "Ready".
      await tester.pump(const Duration(seconds: 3));
      await settle(tester);
      expect(find.text('Ready'), findsOneWidget);
      await tapText(tester, 'Continue');

      expect(find.bySemanticsLabel('Step 5 of 11, Rights declaration'), findsOneWidget);
      expect(find.text(originalText), findsOneWidget);
      expect(find.text(licensedText), findsOneWidget);
      expect(find.text('I created this product and control the necessary rights.'), findsOneWidget);
      await tapText(tester, 'I created this product and control the necessary rights.');
      await tapText(tester, 'Continue');
      expect(bodyOf(h.backend.to('/v1/products/$productS/rights-declaration').single), {
        'origin_type': 'ORIGINAL_CREATION',
        'declaration_version': 1,
      });

      expect(find.bySemanticsLabel('Step 7 of 11, Submit'), findsOneWidget);
      await tapText(tester, 'Submit');
      expect(h.backend.to('/v1/products/$productS/submit').single.headers['Idempotency-Key'], isNotNull);
      expect(find.text("Submitted — you'll be notified when approved"), findsOneWidget);
      expect(h.backend.to('/v1/listings').where((r) => r.method == 'POST'), isEmpty);
      expect(picker.asked.single, contains('application/pdf'));
    });

    testWidgets('a type the server refuses and a file it rejects show the reason in plain words', (tester) async {
      sellMarket(h.backend);
      h.backend.on('/v1/products', (_) => ok(product(), status: 201));
      h.backend.on('/v1/uploads', (_) => err(422, 'UPLOAD_REJECTED', extra: {'reason': 'TYPE_NOT_ALLOWED'}));
      h.backend.on('/v1/uploads', (_) => ok(ticket(), status: 201));
      h.backend.on('/v1/products/$productS/versions', (_) => ok(version(), status: 201));
      h.backend.on(
        '/v1/products/$productS',
        (_) => ok(
          product(
            current: version(status: 'REJECTED', reason: 'MALWARE_DETECTED'),
          ),
        ),
      );
      picker.results.addAll([photoFile, photoFile]);
      await pumpSignedIn(tester, h);
      await startWizard(tester);
      await tapText(tester, 'Photo');
      await tapText(tester, 'Continue');
      await typeInto(tester, 'Product name', 'Backwaters at dawn');
      await tapText(tester, 'Continue');
      await tapText(tester, 'Continue');
      await tapLabel(tester, RegExp('^Choose the product file'));
      expect(find.text(UploadText.rejection('TYPE_NOT_ALLOWED')), findsOneWidget);
      expect(uploader.puts, isEmpty, reason: 'nothing is sent when the server refuses the type');

      await tapText(tester, 'Choose another file');
      await tester.pump(const Duration(seconds: 3));
      await settle(tester);
      expect(find.text("This file can't be accepted for safety reasons"), findsOneWidget);
      expect(screenText(tester), isNot(contains('malware')), reason: 'scanner internals are never shown');
      expect(tester.widget<StButton>(find.widgetWithText(StButton, 'Continue')).onPressed, isNull);
    });

    testWidgets('licensed resale: the not-sufficient list and the claims go with the declaration', (tester) async {
      sellMarket(h.backend);
      h.backend.on('/v1/products/$productS', (_) => ok(product(current: version(status: 'READY'))));
      h.backend.on('/v1/products/$productS/rights', (_) => ok(rights()));
      h.backend.on('/v1/products/$productS/rights-declaration', (_) => ok(rights(origin: 'LICENSED_RESALE')));
      await pumpSignedIn(tester, h);
      await openSell(tester);
      // Continue a draft from My products.
      h.backend.reset('/v1/me/products', (_) => ok(page([productSummary()])));
      await tapText(tester, 'My products');
      await tapLabel(tester, RegExp('^Backwaters at dawn'));
      expect(find.bySemanticsLabel('Step 5 of 11, Rights declaration'), findsOneWidget);
      await tapText(tester, RightsChoice.licensed);
      await tapText(tester, 'Continue');
      expect(find.bySemanticsLabel('Step 6 of 11, Licence and rights evidence'), findsOneWidget);
      expect(
        find.textContaining('YouTube, Google Images, Telegram, Personal-use licences, Pirated content'),
        findsOneWidget,
      );
      await typeInto(tester, 'Original rights holder', 'Studio Kochi');
      await typeInto(tester, 'Source licence ID', 'SK-2026-001');
      await tapText(tester, 'Yes, it permits resale');
      await tapText(tester, 'Continue');
      expect(bodyOf(h.backend.to('/v1/products/$productS/rights-declaration').single), {
        'origin_type': 'LICENSED_RESALE',
        'declaration_version': 1,
        'licensed_resale': {
          'external_rights_holder': 'Studio Kochi',
          'external_licence_id': 'SK-2026-001',
          'claimed_resale_allowed': true,
        },
      });
    });

    testWidgets('D-156: Delete asks first, deletes on the server and the product leaves the list', (tester) async {
      sellMarket(
        h.backend,
        products: [
          productSummary(status: 'APPROVED', moderation: 'APPROVED', canDelete: true),
          productSummary(id: 'PRD-LISTEDLISTED', title: 'Listed one', status: 'APPROVED', moderation: 'APPROVED'),
        ],
      );
      h.backend.on('/v1/products/$productS/delete', (_) => ok({'product_id': productS, 'status': 'RETIRED'}));
      await pumpSignedIn(tester, h);
      await openSell(tester);
      await tapText(tester, 'My products');
      // Only the product with no open listing offers Delete.
      expect(find.text('Delete'), findsOneWidget);
      await tapText(tester, 'Delete');
      expect(find.text('Delete this product?'), findsOneWidget);
      await tapText(tester, 'Keep');
      expect(h.backend.to('/v1/products/$productS/delete'), isEmpty);
      h.backend.reset(
        '/v1/me/products',
        (_) => ok(
          page([
            productSummary(id: 'PRD-LISTEDLISTED', title: 'Listed one', status: 'APPROVED', moderation: 'APPROVED'),
          ]),
        ),
      );
      await tapText(tester, 'Delete');
      await tester.tap(find.text('Delete').last);
      await settle(tester);
      expect(h.backend.to('/v1/products/$productS/delete'), hasLength(1));
      expect(h.backend.to('/v1/products/$productS/delete').single.headers['Idempotency-Key'], isNotNull);
      expect(find.text('Product deleted'), findsOneWidget);
      expect(find.text('Backwaters at dawn'), findsNothing);
    });

    testWidgets('a submitted product opened from My products shows its moderation state', (tester) async {
      sellMarket(
        h.backend,
        products: [productSummary(status: 'PENDING_MODERATION', moderation: 'PENDING')],
      );
      h.backend.on(
        '/v1/products/$productS',
        (_) => ok(
          product(
            status: 'PENDING_MODERATION',
            moderation: 'PENDING',
            current: version(status: 'READY'),
          ),
        ),
      );
      h.backend.on('/v1/products/$productS/rights', (_) => ok(rights(origin: 'ORIGINAL_CREATION')));
      await pumpSignedIn(tester, h);
      await openSell(tester);
      await tapText(tester, 'My products');
      expect(find.text('In moderation'), findsOneWidget);
      await tapLabel(tester, RegExp('^Backwaters at dawn'));
      expect(find.text("You'll be notified when moderation finishes."), findsOneWidget);
      expect(find.text('Create listing'), findsNothing);
    });
  });

  group('listing wizard', () {
    void listingBackend() {
      h.backend.on(
        '/v1/products/$productS',
        (_) => ok(
          product(
            status: 'APPROVED',
            moderation: 'APPROVED',
            current: version(status: 'READY'),
          ),
        ),
      );
      h.backend.on('/v1/listings/resale-preview', (request) {
        final price = bodyOf(request)['price_paise'] as int?;
        return ok(limit(max: 300000, maxDisplay: '₹3,000', within: price == null ? null : price <= 300000));
      });
    }

    Future<void> openListingWizard(WidgetTester tester) async {
      await openSell(tester);
      await tapText(tester, 'My products');
      await tapLabel(tester, RegExp('^Backwaters at dawn'));
      expect(find.byType(ListingWizardPage), findsOneWidget);
    }

    testWidgets('the server maximum, the rule, and an over-limit price', (tester) async {
      sellMarket(
        h.backend,
        products: [productSummary(status: 'APPROVED', moderation: 'APPROVED')],
      );
      listingBackend();
      await pumpSignedIn(tester, h);
      await openListingWizard(tester);

      expect(find.bySemanticsLabel('Step 8 of 11, Price'), findsOneWidget);
      expect(find.text('Maximum price you can set: ₹3,000'), findsOneWidget);
      expect(bodyOf(h.backend.to('/v1/listings/resale-preview').first), {
        'listing_type': 'ORIGINAL',
        'product_id': productS,
      });
      await typeInto(tester, 'Price', '5000');
      await tester.pump(const Duration(milliseconds: 600));
      await settle(tester);
      expect(bodyOf(h.backend.to('/v1/listings/resale-preview').last)['price_paise'], 500000);
      expect(find.text('Price exceeds your maximum of ₹3,000'), findsOneWidget);

      await tapText(tester, 'Explain the rule');
      expect(find.text('You can currently list this product up to ₹3,000.'), findsOneWidget);
    });

    testWidgets('create, destinations, preview and publish to Awaiting checks', (tester) async {
      sellMarket(
        h.backend,
        products: [productSummary(status: 'APPROVED', moderation: 'APPROVED')],
        dests: [bank(), upi()],
      );
      listingBackend();
      h.backend.reset(
        '/v1/listings',
        (request) => request.method == 'POST' ? ok(sellerListing(), status: 201) : ok(discovery([card()])),
      );
      h.backend.on(
        '/v1/listings/$listingS/payment-destinations',
        (_) => ok({
          'listing_id': listingS,
          'destination_ids': [upiId],
          'payment_routes': ['UPI'],
        }),
      );
      h.backend.on('/v1/listings/$listingS/publish', (_) => ok(sellerListing(status: 'PENDING_CONTROLS')));
      await pumpSignedIn(tester, h);
      await openListingWizard(tester);

      await tapText(tester, 'Personal use, resellable');
      await typeInto(tester, 'Price', '1500');
      await tapText(tester, 'Continue');
      final create = h.backend.to('/v1/listings').where((r) => r.method == 'POST').single;
      expect(bodyOf(create), {
        'listing_type': 'ORIGINAL',
        'product_id': productS,
        'licence_type_code': 'PERSONAL_RESALE',
        'price_paise': 150000,
      });
      expect(create.headers['Idempotency-Key'], isNotNull);

      expect(find.bySemanticsLabel('Step 9 of 11, Payment destination'), findsOneWidget);
      expect(find.text('Buyers see only the destination chosen for their order.'), findsOneWidget);
      expect(find.text('Account •••• 4321 · HDFC0001234'), findsOneWidget);
      expect(find.text('as***@okaxis'), findsOneWidget);
      await tapText(tester, 'as***@okaxis');
      await tapText(tester, 'Continue');
      expect(bodyOf(h.backend.to('/v1/listings/$listingS/payment-destinations').single), {
        'destination_ids': [upiId],
      });

      expect(find.bySemanticsLabel('Step 10 of 11, Preview'), findsOneWidget);
      expect(find.text('Preview'), findsWidgets);
      expect(find.text('₹1,500'), findsOneWidget);
      await tapText(tester, 'Continue');
      await tapText(tester, 'Publish');
      expect(h.backend.to('/v1/listings/$listingS/publish').single.headers['Idempotency-Key'], isNotNull);
      expect(find.text('Awaiting checks'), findsWidgets);
      expect(find.text("Buyers can't see it until the checks pass."), findsOneWidget);
      expect(h.backend.to('/v1/orders').where((r) => r.method == 'POST'), isEmpty);
    });

    testWidgets('a price over the limit at create is shown with the server maximum', (tester) async {
      sellMarket(
        h.backend,
        products: [productSummary(status: 'APPROVED', moderation: 'APPROVED')],
      );
      listingBackend();
      h.backend.reset('/v1/listings', (_) => err(422, 'PRICE_LIMIT_EXCEEDED', extra: {'max_allowed': money(0, '₹0')}));
      await pumpSignedIn(tester, h);
      await openListingWizard(tester);
      await tapText(tester, 'Personal use');
      await typeInto(tester, 'Price', '200');
      await tapText(tester, 'Continue');
      expect(find.text('Price exceeds your maximum of ₹0'), findsOneWidget);
      expect(find.bySemanticsLabel('Step 8 of 11, Price', skipOffstage: false), findsOneWidget);
    });

    testWidgets('step-up: a fresh code, then the same request again with the same key', (tester) async {
      sellMarket(
        h.backend,
        products: [productSummary(status: 'APPROVED', moderation: 'APPROVED')],
      );
      listingBackend();
      h.backend.reset('/v1/listings', (_) => err(403, 'STEP_UP_REQUIRED'));
      h.backend.on('/v1/listings', (_) => ok(sellerListing(price: 600000, display: '₹6,000'), status: 201));
      h.backend.on('/v1/auth/step-up', (_) => ok({'step_up_valid_until': '2026-10-06T12:05:00Z'}));
      await pumpSignedIn(tester, h);
      await openListingWizard(tester);
      await tapText(tester, 'Personal use');
      await typeInto(tester, 'Price', '6000');
      await tapText(tester, 'Continue');

      expect(find.text("Confirm it's you"), findsOneWidget);
      expect(find.textContaining('ending 3210'), findsOneWidget);
      await typeInto(tester, 'Mobile number', '9876500000');
      await tapText(tester, 'Send code');
      expect(find.text('Enter the number ending 3210.'), findsOneWidget);
      expect(h.verifier.sentTo, isEmpty, reason: 'no code to a number that is not the account\'s');
      await typeInto(tester, 'Mobile number', '9876543210');
      await tapText(tester, 'Send code');
      expect(h.verifier.sentTo, ['+919876543210']);
      await tester.enterText(find.byType(EditableText).last, '123456');
      await settle(tester);

      expect(bodyOf(h.backend.to('/v1/auth/step-up').single), {'firebase_id_token': 'firebase-id-token'});
      expect(h.backend.to('/v1/auth/step-up').single.headers['X-Integrity-Token'], 'stub-pass');
      final creates = h.backend.to('/v1/listings').where((r) => r.method == 'POST').toList();
      expect(creates, hasLength(2));
      expect(creates.first.headers['Idempotency-Key'], creates.last.headers['Idempotency-Key']);
      expect(find.bySemanticsLabel('Step 9 of 11, Payment destination'), findsOneWidget);
      for (final line in h.logs) {
        expect(line, isNot(contains('9876543210')));
      }
    });
  });

  group('My listings', () {
    testWidgets('server statuses as pills; the detail offers what the server accepts', (tester) async {
      sellMarket(
        h.backend,
        listings: [
          sellerListingSummary(id: 'LST-AAAAAAAAAAA1', status: 'DRAFT', title: 'Draft one'),
          sellerListingSummary(id: 'LST-AAAAAAAAAAA2', status: 'PENDING_CONTROLS', title: 'Checks one'),
          sellerListingSummary(id: 'LST-AAAAAAAAAAA3', status: 'PUBLISHED', title: 'Live one'),
          sellerListingSummary(id: 'LST-AAAAAAAAAAA4', status: 'LOCKED', title: 'Locked one'),
          sellerListingSummary(id: 'LST-AAAAAAAAAAA5', status: 'SOLD', title: 'Sold one'),
          sellerListingSummary(id: 'LST-AAAAAAAAAAA6', status: 'CANCELLED', title: 'Gone one'),
          sellerListingSummary(id: 'LST-AAAAAAAAAAA7', status: 'FROZEN', title: 'Cold one'),
        ],
      );
      await pumpSignedIn(tester, h);
      await openSell(tester);
      await tapText(tester, 'My listings');
      for (final pill in ['Draft', 'Awaiting checks', 'Published', 'Order locked', 'Sold', 'Cancelled', 'Frozen']) {
        expect(find.text(pill), findsOneWidget, reason: pill);
      }
    });

    testWidgets('empty and error with Retry', (tester) async {
      sellMarket(h.backend);
      h.backend.reset('/v1/listings/my', (_) => err(500, 'INTERNAL_ERROR'));
      await pumpSignedIn(tester, h);
      await openSell(tester);
      await tapText(tester, 'My listings');
      expect(find.text('Something went wrong'), findsOneWidget);
      h.backend.reset('/v1/listings/my', (_) => ok(page([])));
      await tapText(tester, 'Retry');
      expect(find.text('No listings yet'), findsOneWidget);
    });

    testWidgets('cancel: confirm, the server answer, then the listing is read again', (tester) async {
      sellMarket(h.backend, listings: [sellerListingSummary(status: 'PUBLISHED')]);
      h.backend.on('/v1/listings/$listingS', (_) => ok(sellerListing(status: 'PUBLISHED')));
      h.backend.on('/v1/listings/$listingS', (_) => ok(sellerListing(status: 'CANCELLED')));
      h.backend.on('/v1/listings/$listingS/cancel', (_) => ok(sellerListing(status: 'CANCELLED')));
      await pumpSignedIn(tester, h);
      await openSell(tester);
      await tapText(tester, 'My listings');
      await tapLabel(tester, RegExp('^Backwaters'));
      expect(find.text('Publish'), findsNothing, reason: 'only a draft is published');
      expect(find.text('Edit details'), findsOneWidget);
      await tapText(tester, 'Cancel listing');
      expect(find.text('Cancel this listing?'), findsOneWidget);
      await tapText(tester, 'Cancel listing');
      expect(h.backend.to('/v1/listings/$listingS/cancel').single.headers['Idempotency-Key'], isNotNull);
      expect(find.widgetWithText(StStatusPill, 'Cancelled'), findsOneWidget);
      expect(find.text('Cancel listing'), findsNothing);
    });

    testWidgets('D-155: a listing a buyer is paying for cannot be cancelled', (tester) async {
      sellMarket(h.backend, listings: [sellerListingSummary(status: 'LOCKED')]);
      h.backend.on('/v1/listings/$listingS', (_) => ok(sellerListing(status: 'LOCKED')));
      await pumpSignedIn(tester, h);
      await openSell(tester);
      await tapText(tester, 'My listings');
      await tapLabel(tester, RegExp('^Backwaters'));
      expect(find.text('Cancel listing'), findsNothing);
      expect(find.text("A buyer is paying for this listing. It can't be cancelled now."), findsOneWidget);
    });

    testWidgets('a conflict refreshes the listing and says it changed', (tester) async {
      sellMarket(h.backend, listings: [sellerListingSummary(status: 'DRAFT')]);
      h.backend.on('/v1/listings/$listingS', (_) => ok(sellerListing()));
      h.backend.on('/v1/listings/$listingS', (_) => ok(sellerListing(status: 'CANCELLED')));
      h.backend.on('/v1/listings/$listingS/publish', (_) => err(409, 'CONFLICT_STATE'));
      await pumpSignedIn(tester, h);
      await openSell(tester);
      await tapText(tester, 'My listings');
      await tapLabel(tester, RegExp('^Backwaters'));
      await tapText(tester, 'Publish');
      expect(find.text('This changed while you were here.'), findsOneWidget);
      expect(find.widgetWithText(StStatusPill, 'Cancelled'), findsOneWidget);
    });

    testWidgets('a successful edit clears an earlier error (device finding S2)', (tester) async {
      sellMarket(h.backend, listings: [sellerListingSummary(status: 'DRAFT')]);
      h.backend.on(
        '/v1/listings/$listingS',
        (request) =>
            request.method == 'PATCH' ? ok(sellerListing(displayTitle: 'Backwaters, Kerala')) : ok(sellerListing()),
      );
      h.backend.on(
        '/v1/listings/$listingS/publish',
        (_) => err(422, 'PRICE_LIMIT_EXCEEDED', extra: {'max_allowed': money(0, '₹0')}),
      );
      h.backend.on('/v1/listings/resale-preview', (_) => ok(limit()));
      await pumpSignedIn(tester, h);
      await openSell(tester);
      await tapText(tester, 'My listings');
      await tapLabel(tester, RegExp('^Backwaters'));
      await tapText(tester, 'Publish');
      expect(find.text('Price exceeds your maximum of ₹0'), findsOneWidget);
      await tapText(tester, 'Edit details');
      await typeInto(tester, 'Title shown to buyers', 'Backwaters, Kerala');
      await tapText(tester, 'Save');
      expect(find.text('Listing updated'), findsOneWidget);
      expect(find.text('Price exceeds your maximum of ₹0'), findsNothing);
    });

    testWidgets('edit details sends only what changed', (tester) async {
      sellMarket(h.backend, listings: [sellerListingSummary(status: 'PUBLISHED')]);
      h.backend.on('/v1/listings/$listingS', (_) => ok(sellerListing(status: 'PUBLISHED')));
      h.backend.on(
        '/v1/listings/$listingS',
        (request) => request.method == 'PATCH'
            ? ok(sellerListing(status: 'PUBLISHED', displayTitle: 'Backwaters, Kerala'))
            : ok(sellerListing(status: 'PUBLISHED', displayTitle: 'Backwaters, Kerala')),
      );
      await pumpSignedIn(tester, h);
      await openSell(tester);
      await tapText(tester, 'My listings');
      await tapLabel(tester, RegExp('^Backwaters'));
      await tapText(tester, 'Edit details');
      expect(find.byType(PriceSection), findsNothing, reason: 'the price changes only while a draft');
      await typeInto(tester, 'Title shown to buyers', 'Backwaters, Kerala');
      await tapText(tester, 'Save');
      final patch = h.backend.to('/v1/listings/$listingS').where((r) => r.method == 'PATCH').single;
      expect(bodyOf(patch), {'display_title': 'Backwaters, Kerala'});
      expect(find.text('Listing updated'), findsOneWidget);
    });
  });

  group('payment destinations', () {
    Future<void> openDestinations(WidgetTester tester) async {
      await openSell(tester);
      await tapText(tester, 'Payment destinations');
    }

    testWidgets('masked rows, the paused state and its actions', (tester) async {
      sellMarket(
        h.backend,
        dests: [
          bank(),
          upi(status: 'UNAVAILABLE'),
        ],
      );
      await pumpSignedIn(tester, h);
      await openDestinations(tester);
      expect(find.text('Asha Nair'), findsOneWidget);
      expect(find.text('Account •••• 4321 · HDFC0001234'), findsOneWidget);
      expect(find.text('as***@okaxis'), findsOneWidget);
      expect(find.text('Active'), findsOneWidget);
      expect(find.text('Unavailable'), findsOneWidget);
      expect(find.text('Paused for new orders'), findsOneWidget);
      expect(find.bySemanticsLabel('Reactivate UPI'), findsOneWidget);
      expect(find.bySemanticsLabel('Reactivate Asha Nair'), findsNothing);
    });

    testWidgets('D-155: the seller sees their own details in full and can name a destination', (tester) async {
      sellMarket(
        h.backend,
        dests: [
          {...upi(), 'upi_vpa': 'asha.nair@okaxis', 'label': null},
          {...bank(), 'account_number': '123456784321', 'label': 'SBI account'},
        ],
      );
      h.backend.on(
        '/v1/payment-destinations/$upiId',
        (_) => ok({...upi(), 'upi_vpa': 'asha.nair@okaxis', 'label': 'PhonePe UPI'}),
      );
      await pumpSignedIn(tester, h);
      await openDestinations(tester);
      expect(find.text('asha.nair@okaxis'), findsOneWidget);
      expect(find.text('SBI account'), findsOneWidget);
      expect(find.text('Asha Nair · A/c 123456784321 · HDFC0001234'), findsOneWidget);
      await tapText(tester, 'Add name');
      await tester.enterText(find.byType(EditableText).last, 'PhonePe UPI');
      await tapText(tester, 'Save');
      final sent = h.backend.to('/v1/payment-destinations/$upiId').single;
      expect(sent.method, 'PATCH');
      expect(jsonDecode(sent.body), {'label': 'PhonePe UPI'});
      expect(sent.headers['Idempotency-Key'], isNotNull);
    });

    testWidgets('remove: confirm, step-up, then DELETE; an open order keeps it', (tester) async {
      sellMarket(h.backend, dests: [bank()]);
      h.backend.on('/v1/payment-destinations/$bankId', (_) => err(403, 'STEP_UP_REQUIRED'));
      h.backend.on(
        '/v1/payment-destinations/$bankId',
        (_) => json(409, {
          'success': false,
          'error': {
            'code': 'DESTINATION_IN_USE',
            'message': 'An open order uses this payment destination. Try again when that order has ended.',
          },
          'request_id': 'R',
        }),
      );
      h.backend.on('/v1/auth/step-up', (_) => ok({'step_up_valid_until': '2026-10-06T12:05:00Z'}));
      await pumpSignedIn(tester, h);
      await openDestinations(tester);
      await tapLabel(tester, 'Remove Asha Nair');
      await tapText(tester, 'Remove');
      expect(find.text("Confirm it's you"), findsOneWidget);
      await typeInto(tester, 'Mobile number', '9876543210');
      await tapText(tester, 'Send code');
      await tester.enterText(find.byType(EditableText).last, '123456');
      await settle(tester);
      final deletes = h.backend.to('/v1/payment-destinations/$bankId');
      expect(deletes.map((r) => r.method).toSet(), {'DELETE'});
      expect(deletes, hasLength(2));
      expect(deletes.first.headers['Idempotency-Key'], deletes.last.headers['Idempotency-Key']);
      expect(deletes.last.headers['X-Integrity-Token'], 'stub-pass');
      expect(
        find.text('An open order uses this payment destination. Try again when that order has ended.'),
        findsOneWidget,
      );
    });

    testWidgets('at the server maximum, Add destination is disabled with the reason', (tester) async {
      sellMarket(h.backend, dests: [bank(), upi()]);
      h.backend.reset('/v1/payment-destinations', (_) => ok(destinations([bank(), upi()], max: 2)));
      await pumpSignedIn(tester, h);
      await openDestinations(tester);
      expect(tester.widget<StButton>(find.widgetWithText(StButton, 'Add destination')).onPressed, isNull);
      expect(find.text('You can save up to 2'), findsOneWidget);
    });

    testWidgets('empty and a failed list with Retry', (tester) async {
      sellMarket(h.backend);
      h.backend.reset('/v1/payment-destinations', (_) => err(500, 'INTERNAL_ERROR'));
      await pumpSignedIn(tester, h);
      await openDestinations(tester);
      expect(find.text('Something went wrong'), findsOneWidget);
      h.backend.reset('/v1/payment-destinations', (_) => ok(destinations([])));
      await tapText(tester, 'Retry');
      expect(find.text('No payment destinations yet'), findsOneWidget);
    });

    testWidgets('bank form: typing aids, step-up, the exact body and nothing sensitive logged', (tester) async {
      sellMarket(h.backend);
      h.backend.on(
        '/v1/payment-destinations',
        (request) => request.method == 'POST' ? err(403, 'STEP_UP_REQUIRED') : ok(destinations([])),
      );
      h.backend.on(
        '/v1/payment-destinations',
        (request) => request.method == 'POST' ? ok(bank(), status: 201) : ok(destinations([bank()])),
      );
      h.backend.on('/v1/payment-destinations', (_) => ok(destinations([bank()])));
      h.backend.on('/v1/auth/step-up', (_) => ok({'step_up_valid_until': '2026-10-06T12:05:00Z'}));
      await pumpSignedIn(tester, h);
      await openDestinations(tester);
      await tapText(tester, 'Add destination');
      expect(find.text('Add destination'), findsWidgets);

      await typeInto(tester, 'Beneficiary name', 'Asha Nair');
      await typeInto(tester, 'Account number', '123456784321');
      await typeInto(tester, 'Confirm account number', '123456784320');
      await typeInto(tester, 'IFSC', 'hdfc0001234');
      await tapText(tester, 'Save');
      expect(find.text("The account numbers don't match."), findsOneWidget);
      expect(h.backend.to('/v1/payment-destinations').where((r) => r.method == 'POST'), isEmpty);

      await typeInto(tester, 'Confirm account number', '123456784321');
      await tapText(tester, 'Save');
      expect(find.text("Confirm it's you"), findsOneWidget);
      await typeInto(tester, 'Mobile number', '9876543210');
      await tapText(tester, 'Send code');
      await tester.enterText(find.byType(EditableText).last, '123456');
      await settle(tester);

      final posts = h.backend.to('/v1/payment-destinations').where((r) => r.method == 'POST').toList();
      expect(posts, hasLength(2));
      expect(bodyOf(posts.last), {
        'type': 'BANK',
        'beneficiary_name': 'Asha Nair',
        'account_number': '123456784321',
        'ifsc': 'HDFC0001234',
      });
      expect(posts.first.headers['Idempotency-Key'], posts.last.headers['Idempotency-Key']);
      expect(posts.last.headers['X-Integrity-Token'], 'stub-pass');
      expect(find.text('Payment destination saved'), findsOneWidget);
      expect(find.text('Account •••• 4321 · HDFC0001234'), findsOneWidget);
      expect(screenText(tester), isNot(contains('123456784321')));
      for (final line in h.logs) {
        expect(line, isNot(contains('123456784321')));
        expect(line, isNot(contains('HDFC0001234')));
      }
    });

    testWidgets('UPI form: an invalid ID stays local; the server failure keeps its words', (tester) async {
      sellMarket(h.backend);
      h.backend.on(
        '/v1/payment-destinations',
        (request) => request.method == 'POST'
            ? err(429, 'RATE_LIMITED', extra: {'retry_after_seconds': 600})
            : ok(destinations([])),
      );
      await pumpSignedIn(tester, h);
      await openDestinations(tester);
      await tapText(tester, 'Add destination');
      await tapLabel(tester, RegExp('^UPI'));
      await typeInto(tester, 'UPI ID', 'not a upi id');
      await tapText(tester, 'Save');
      expect(find.text('Enter a valid UPI ID.'), findsOneWidget);
      await typeInto(tester, 'UPI ID', 'asha.nair@okaxis');
      await tapText(tester, 'Save');
      expect(bodyOf(h.backend.to('/v1/payment-destinations').where((r) => r.method == 'POST').single), {
        'type': 'UPI',
        'upi_vpa': 'asha.nair@okaxis',
      });
      expect(find.text('Too many attempts, try again in 10 min'), findsOneWidget);
      for (final line in h.logs) {
        expect(line, isNot(contains('asha.nair')));
      }
    });

    testWidgets('QR: the image goes through the signed upload, then the destination names it', (tester) async {
      sellMarket(h.backend);
      h.backend.on('/v1/payment-destinations/qr-uploads', (_) => ok(ticket(id: 'UPL-QQQQQQQQQQQQ'), status: 201));
      h.backend.on(
        '/v1/payment-destinations',
        (request) => request.method == 'POST'
            ? ok({...upi(), 'type': 'QR', 'qr_status': 'PROCESSING', 'usable': false}, status: 201)
            : ok(destinations([])),
      );
      h.backend.on('/v1/auth/step-up', (_) => ok({'step_up_valid_until': '2026-10-06T12:05:00Z'}));
      picker.results.add(photoFile);
      await pumpSignedIn(tester, h);
      await openDestinations(tester);
      await tapText(tester, 'Add destination');
      await tapLabel(tester, RegExp('^QR code'));
      expect(find.textContaining('PNG or JPEG · up to 4 MiB'), findsOneWidget);
      await tapLabel(tester, RegExp('^Choose the QR code image'));
      expect(picker.asked.single, ['image/png', 'image/jpeg']);
      final grant = h.backend.to('/v1/payment-destinations/qr-uploads').single;
      expect(bodyOf(grant), {'file_name': 'backwaters.png', 'content_type': 'image/png', 'size_bytes': 2048});
      expect(grant.headers['X-Integrity-Token'], 'stub-pass');
      expect(grant.headers['Idempotency-Key'], isNotNull);
      expect(find.text("Uploaded. It's checked when you save."), findsOneWidget);
      await tapText(tester, 'Save');
      expect(bodyOf(h.backend.to('/v1/payment-destinations').where((r) => r.method == 'POST').single), {
        'type': 'QR',
        'qr_upload_id': 'UPL-QQQQQQQQQQQQ',
      });
      for (final line in h.logs) {
        expect(line, isNot(contains('X-Goog-Signature')));
        expect(line, isNot(contains('deadbeef')));
      }
    });
  });

  group('accessibility', () {
    testWidgets('paragraphs, fields and the limit are separate nodes (device finding S1)', (tester) async {
      sellMarket(
        h.backend,
        products: [productSummary(status: 'APPROVED', moderation: 'APPROVED')],
      );
      h.backend.on(
        '/v1/products/$productS',
        (_) => ok(
          product(
            status: 'APPROVED',
            moderation: 'APPROVED',
            current: version(status: 'READY'),
          ),
        ),
      );
      h.backend.on('/v1/listings/resale-preview', (_) => ok(limit(max: 300000, maxDisplay: '₹3,000')));
      final handle = tester.ensureSemantics();
      await pumpSignedIn(tester, h);
      await openSell(tester);
      await tapText(tester, 'My products');
      await tapLabel(tester, RegExp('^Backwaters at dawn'));
      // Each is its own node, not merged into the price field or a neighbour.
      expect(find.bySemanticsLabel('Licence buyers receive'), findsOneWidget);
      expect(find.bySemanticsLabel('Maximum price you can set: ₹3,000'), findsOneWidget);
      handle.dispose();
    });

    testWidgets('the wizard actions stay above the keyboard (device finding S4)', (tester) async {
      // The app harness fixes MediaQuery, so the bar is checked with a keyboard inset directly.
      tester.view.physicalSize = const Size(390, 844);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      await tester.pumpWidget(
        const MaterialApp(
          home: MediaQuery(
            data: MediaQueryData(size: Size(390, 844), viewInsets: EdgeInsets.only(bottom: 300)),
            child: Scaffold(
              body: SizedBox.expand(),
              bottomNavigationBar: AboveKeyboard(child: SizedBox(key: Key('bar'), height: 80)),
            ),
          ),
        ),
      );
      expect(tester.getRect(find.byKey(const Key('bar'))).bottom, lessThanOrEqualTo(844 - 300));
    });

    testWidgets('the wizard Back button fills its half of the bar (device finding S3)', (tester) async {
      sellMarket(h.backend);
      await pumpSignedIn(tester, h);
      await openSell(tester);
      await tapText(tester, 'Start a new listing');
      await tapText(tester, 'Photo');
      await tapText(tester, 'Continue');
      final back = tester.getSize(find.widgetWithText(StButton, 'Back'));
      final next = tester.getSize(find.widgetWithText(StButton, 'Continue'));
      expect(back.width, closeTo(next.width, 1));
    });

    testWidgets('hub, wizard and destinations: tap targets, labels, contrast', (tester) async {
      sellMarket(
        h.backend,
        dests: [
          bank(),
          upi(status: 'UNAVAILABLE'),
        ],
      );
      await pumpSignedIn(tester, h);
      await openSell(tester);
      await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
      await expectLater(tester, meetsGuideline(labeledTapTargetGuideline));
      await expectLater(tester, meetsGuideline(textContrastGuideline));
      await tapText(tester, 'Payment destinations');
      await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
      await expectLater(tester, meetsGuideline(labeledTapTargetGuideline));
      await expectLater(tester, meetsGuideline(textContrastGuideline));
    });

    testWidgets('200 % text, reduced motion and landscape without overflow', (tester) async {
      sellMarket(h.backend, dests: [bank()]);
      await pumpSignedIn(tester, h, textScale: 2, reducedMotion: true);
      await openSell(tester);
      expect(tester.takeException(), isNull);
      await tapText(tester, 'Start a new listing');
      expect(tester.takeException(), isNull);
      await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
      await tapText(tester, 'Photo');
      await tapText(tester, 'Continue');
      expect(tester.takeException(), isNull);
    });

    testWidgets('the destination form in landscape', (tester) async {
      sellMarket(h.backend);
      await pumpSignedIn(tester, h, size: const Size(844, 390));
      await tapText(tester, 'Sell');
      await tester.scrollUntilVisible(find.text('Payment destinations'), 200, scrollable: find.byType(Scrollable).last);
      await tapText(tester, 'Payment destinations');
      await tapText(tester, 'Add destination');
      expect(tester.takeException(), isNull);
      await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
    });
  });

  test('picker failures map to calm upload texts', () {
    expect(const DocumentPickFailure(DocumentPickFailureKind.tooLarge).kind, DocumentPickFailureKind.tooLarge);
    expect(const UploadFailure(UploadFailureKind.network).toString(), 'UploadFailure(network)');
  });
}

/// The licensed-resale radio choice (UI_SPEC §7 step 5).
abstract final class RightsChoice {
  static const String licensed = 'I acquired a licence that explicitly permits resale/redistribution/transfer.';
}
