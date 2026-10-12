import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:strading/core/network/api_paths.dart';
import 'package:strading/features/sell/data/sell_models.dart';
import 'package:strading/features/sell/data/sell_repository.dart';

/// Guards that keep the consumer app inside its contract and free of admin code.
void main() {
  List<File> sources(String dir, Set<String> extensions) => Directory(
    dir,
  ).listSync(recursive: true).whereType<File>().where((f) => extensions.any((e) => f.path.endsWith(e))).toList();

  test('every API path the app uses exists in the committed consumer contract', () {
    final contract = jsonDecode(File('../backend/openapi/api-v1.json').readAsStringSync()) as Map<String, Object?>;
    final paths = (contract['paths']! as Map<String, Object?>).keys.toSet();
    for (final path in ApiPaths.all) {
      expect(paths, contains(path), reason: '$path is not in backend/openapi/api-v1.json');
      expect(ApiPaths.isConsumerPath(path), isTrue);
    }
  });

  test('every response field HOME and BUY read exists in the committed contract schemas', () {
    final contract = jsonDecode(File('../backend/openapi/api-v1.json').readAsStringSync()) as Map<String, Object?>;
    final schemas = (contract['components']! as Map<String, Object?>)['schemas']! as Map<String, Object?>;
    Set<String> fields(String name) =>
        ((schemas[name]! as Map<String, Object?>)['properties']! as Map<String, Object?>).keys.toSet();
    const read = {
      'MoneyOut': ['amount_paise', 'display'],
      'RewardOut': ['display', 'label'],
      'strading__listings__views__LicenceOut': ['code', 'name', 'resale_allowed', 'transferable'],
      'PriceBandOut': ['band_id', 'min', 'max'],
      'DiscoveryOut': ['items', 'next_cursor', 'price_bands'],
      'ListingCardOut': [
        'listing_id',
        'product_id',
        'product_type',
        'title',
        'price',
        'purchase_reward',
        'licence',
        'preview_url',
      ],
      'PublicListingOut': [
        'listing_id',
        'product_id',
        'product_type',
        'title',
        'description',
        'price',
        'purchase_reward',
        'reward_disclaimer',
        'licence',
        'preview_url',
        'file_info',
        'version_no',
      ],
      'FileInfoOut': ['content_type', 'size_bytes'],
      'ListingOut': ['listing_id', 'product_id', 'title', 'description', 'price', 'licence', 'status'],
      'ReviewListOut': ['items', 'next_cursor', 'summary'],
      'ReviewOut': ['review_id', 'rating', 'reviewer', 'text', 'created_at'],
      'ReviewSummaryOut': ['average_rating', 'count'],
      'ReportIn': ['category', 'reason', 'listing_id'],
      'ReportOut': ['report_id', 'message'],
      'RewardSummaryOut': ['total'],
      'RewardTotalsOut': ['purchase_rewards'],
      'OrderListOut': ['items', 'next_cursor'],
      'OrderSummaryOut': ['order_id', 'title', 'amount', 'created_at', 'status'],
      'ListingListOut': ['items', 'next_cursor'],
      'ListingSummaryOut': ['listing_id', 'title', 'price', 'created_at', 'status'],
    };
    for (final entry in read.entries) {
      expect(fields(entry.key), containsAll(entry.value), reason: entry.key);
    }
  });

  test('every field SELL sends or reads exists in the committed contract schemas', () {
    final contract = jsonDecode(File('../backend/openapi/api-v1.json').readAsStringSync()) as Map<String, Object?>;
    final schemas = (contract['components']! as Map<String, Object?>)['schemas']! as Map<String, Object?>;
    Map<String, Object?> properties(String name) =>
        (schemas[name]! as Map<String, Object?>)['properties']! as Map<String, Object?>;
    const used = {
      // Responses read by the SELL models.
      'ProductOut': [
        'product_id',
        'product_type',
        'title',
        'description',
        'tags',
        'status',
        'moderation_status',
        'current_version',
      ],
      'VersionOut': ['version_id', 'version_no', 'status', 'rejection_reason', 'preview_url'],
      'ProductListOut': ['items', 'next_cursor'],
      'ProductSummaryOut': [
        'product_id',
        'product_type',
        'title',
        'status',
        'moderation_status',
        'current_version_status',
        'created_at',
      ],
      'DeclarationPolicyOut': ['version', 'texts'],
      'DeclarationTextsOut': ['ORIGINAL_CREATION', 'LICENSED_RESALE'],
      'RightsOut': ['origin_type', 'verification_status', 'evidence_status', 'evidence'],
      'EvidenceOut': ['evidence_id', 'evidence_type', 'status', 'review_status', 'rejection_reason'],
      'UploadOut': ['upload_id', 'method', 'signed_put_url', 'required_headers', 'expires_at'],
      'ListingLimitOut': ['max_allowed', 'min_allowed', 'within_limit', 'explanation'],
      'ListingOut': [
        'listing_id',
        'product_id',
        'listing_type',
        'source_license_id',
        'title',
        'description',
        'display_title',
        'display_description',
        'price',
        'licence',
        'status',
        'available_to_buyers',
        'created_at',
        'published_at',
        'sold_at',
        'cancelled_at',
      ],
      'ListingSummaryOut': ['listing_id', 'listing_type', 'title', 'price', 'status', 'created_at'],
      'ListingDestinationsOut': ['destination_ids'],
      'DestinationOut': [
        'destination_id',
        'type',
        'status',
        'beneficiary_name',
        'account_last4',
        'ifsc',
        'upi_vpa_masked',
        'qr_status',
        'usable',
      ],
      'DestinationListOut': ['items', 'max_destinations'],
      'StepUpOut': ['step_up_valid_until'],
      // Request bodies the SELL repository sends (each model forbids unknown fields).
      'ProductCreateIn': ['product_type', 'title', 'description', 'tags'],
      'UploadIn': ['purpose', 'product_id', 'file_name', 'content_type', 'size_bytes'],
      'VersionIn': ['upload_id'],
      'DeclarationIn': ['origin_type', 'declaration_version', 'licensed_resale'],
      'LicensedResaleIn': [
        'external_rights_holder',
        'external_licence_id',
        'external_licence_name',
        'claimed_resale_allowed',
        'claimed_transfer_allowed',
        'external_licence_expires_at',
      ],
      'strading__api__routes__product_schemas__EvidenceIn': ['upload_id', 'evidence_type'],
      'ListingLimitIn': ['listing_type', 'product_id', 'source_license_id', 'price_paise'],
      'ListingCreateIn': ['listing_type', 'product_id', 'licence_type_code', 'price_paise'],
      'ListingUpdateIn': ['display_title', 'display_description', 'price_paise'],
      'ListingDestinationsIn': ['destination_ids'],
      'FileIn': ['file_name', 'content_type', 'size_bytes'],
      'DestinationCreateIn': ['type', 'beneficiary_name', 'account_number', 'ifsc', 'upi_vpa', 'qr_upload_id'],
      'StepUpIn': ['firebase_id_token'],
    };
    for (final entry in used.entries) {
      expect(properties(entry.key).keys, containsAll(entry.value), reason: entry.key);
    }
    List<Object?> enumOf(String schema, String field) =>
        (properties(schema)[field]! as Map<String, Object?>)['enum']! as List<Object?>;
    expect(enumOf('ProductCreateIn', 'product_type'), kProductTypes, reason: 'the wizard offers the contract types');
    expect(
      enumOf('strading__api__routes__product_schemas__EvidenceIn', 'evidence_type'),
      EvidenceType.values.map((t) => t.code),
    );
    expect(enumOf('UploadIn', 'purpose'), UploadPurpose.values.map((p) => p.code));
  });

  test('SELL never touches orders, checkout or payment evidence (later gates)', () {
    for (final file in sources('lib/features/sell', {'.dart'})) {
      final text = file.readAsStringSync();
      for (final banned in [
        'ApiPaths.orders',
        '/v1/orders',
        'evidence-uploads',
        'seller-payment-evidence',
        'payment-not-received',
      ]) {
        expect(text.contains(banned), isFalse, reason: '${file.path} references $banned');
      }
    }
  });

  test('checkout is not built yet: the app never creates an order (D-5, later gate)', () {
    for (final file in sources('lib', {'.dart'})) {
      final text = file.readAsStringSync();
      expect(RegExp(r"send\(\s*'POST',\s*ApiPaths\.orders").hasMatch(text), isFalse, reason: file.path);
      expect(text.contains('payment_route'), isFalse, reason: '${file.path} chooses a payment route');
    }
  });

  test('the consumer app contains no admin API code, hosts or routes', () {
    final files = [
      ...sources('lib', {'.dart'}),
      ...sources('android/app/src', {'.kt', '.xml', '.kts'}),
      File('android/app/build.gradle.kts'),
    ];
    final banned = [
      RegExp(r'/v1/admin\b'),
      RegExp(r'admin[-_]api'),
      RegExp(r'__Host-strading-admin'),
      RegExp('admin_bootstrap'),
    ];
    for (final file in files) {
      final text = file.readAsStringSync();
      for (final pattern in banned) {
        final hits = pattern.allMatches(text).where((m) {
          // Allowed only inside the guards that refuse admin paths and hosts.
          final line = text.substring(text.lastIndexOf('\n', m.start) + 1, text.indexOf('\n', m.start));
          return !line.contains('startsWith') && !line.contains('never talk to the admin');
        });
        expect(hits, isEmpty, reason: '${file.path} references "${pattern.pattern}"');
      }
    }
  });

  test('UI strings never use forbidden value wording', () {
    // UI_SPEC §1 and design system §4: no wallet, quota, earn or cash framing, and no
    // "Payment Successful" (only the backend's COMPLETED status may be shown).
    final forbidden = RegExp(
      r'\b(wallet|quota|remaining balance|today.?s earn|total.?s earn|cash earned|cash balance|asset balance|'
      r'investment return|guaranteed profit|payment successful)\b',
      caseSensitive: false,
    );
    final literal = RegExp(r"'(?:[^'\\\n]|\\.)*'");
    for (final file in sources('lib', {'.dart'})) {
      for (final match in literal.allMatches(file.readAsStringSync())) {
        expect(forbidden.hasMatch(match.group(0)!), isFalse, reason: '${file.path}: ${match.group(0)}');
      }
    }
  });

  test('no secrets, keystores or signing configuration are committed with the app', () {
    expect(
      Directory('.').listSync(recursive: true).whereType<File>().where((f) {
        final p = f.path.toLowerCase();
        return p.endsWith('.jks') ||
            p.endsWith('.keystore') ||
            p.endsWith('key.properties') ||
            p.endsWith('google-services.json');
      }),
      isEmpty,
    );
    final gradle = File('android/app/build.gradle.kts').readAsStringSync();
    expect(
      gradle,
      isNot(contains('signingConfigs.getByName("debug")')),
      reason: 'release is never signed with the debug key',
    );
    expect(gradle, contains('applicationId = "com.strading.app"'));
    expect(gradle, contains('minSdk = 24'));
  });

  test('no production Firebase configuration; the emulator only on the development path (D-092)', () {
    final files = [
      ...sources('lib', {'.dart'}),
      ...sources('android', {'.kt', '.xml', '.kts', '.properties', '.json'}),
      ...sources('config', {'.json'}),
    ];
    final production = [
      RegExp(r'AIza[0-9A-Za-z_\-]{20,}'), // Google API keys
      RegExp(r'firebaseio\.com|firebaseapp\.com|identitytoolkit\.googleapis\.com'),
      RegExp(r'com\.google\.gms\.google-services|google-services'),
    ];
    for (final file in files) {
      final text = file.readAsStringSync();
      for (final pattern in production) {
        expect(pattern.hasMatch(text), isFalse, reason: '${file.path} matches ${pattern.pattern}');
      }
      if (file.path.endsWith('.dart') && !file.path.endsWith('firebase_phone_verifier.dart')) {
        expect(text, isNot(contains('useAuthEmulator')), reason: file.path);
      }
    }
    // Only the local configurations (emulator and USB device) name the emulator.
    for (final file in sources('config', {'.json'})) {
      final names = file.uri.pathSegments.last.startsWith('local');
      expect(file.readAsStringSync().contains('STRADING_FIREBASE_AUTH_EMULATOR'), names, reason: file.path);
    }
  });

  test('the Android manifest keeps the security baseline', () {
    final manifest = File('android/app/src/main/AndroidManifest.xml').readAsStringSync();
    expect(manifest, contains('android:allowBackup="false"'));
    expect(manifest, contains('android:networkSecurityConfig="@xml/network_security_config"'));
    expect(RegExp('android:exported="true"').allMatches(manifest).length, 1, reason: 'only the launcher is exported');
    // The Firebase Auth SDK's exported redirect activities and revocation service are removed (D-092).
    for (final component in ['GenericIdpActivity', 'RecaptchaActivity', 'RevocationBoundService']) {
      expect(RegExp('$component" tools:node="remove"').hasMatch(manifest), isTrue, reason: component);
    }
    final release = File('android/app/src/main/res/xml/network_security_config.xml').readAsStringSync();
    expect(release, contains('cleartextTrafficPermitted="false"'));
    expect(release, isNot(contains('<domain-config')));
  });
}
