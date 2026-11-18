import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:strading/core/network/api_paths.dart';
import 'package:strading/features/messages/data/message_models.dart';
import 'package:strading/features/my/data/my_models.dart';
import 'package:strading/features/owned/data/owned_models.dart';
import 'package:strading/features/sell/data/sell_models.dart';
import 'package:strading/features/sell/data/sell_repository.dart';
import 'package:strading/features/support/data/support_models.dart';
import 'package:strading/features/team/data/team_models.dart';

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

  test('every field TEAM and MY read or send exists in the committed contract, with the same enums', () {
    final contract = jsonDecode(File('../backend/openapi/api-v1.json').readAsStringSync()) as Map<String, Object?>;
    final schemas = (contract['components']! as Map<String, Object?>)['schemas']! as Map<String, Object?>;
    Map<String, Object?> properties(String name) =>
        (schemas[name]! as Map<String, Object?>)['properties']! as Map<String, Object?>;
    const used = {
      'TeamOut': ['referral', 'dashboard'],
      'ReferralCodeOut': ['code', 'share_link', 'status'],
      'ReferralDashboardOut': [
        'total_direct_referrals',
        'active_direct_referrals',
        'level_a_transactions',
        'eligible_volume',
        'commission_earned_today',
        'commission_earned_total',
        'commission_pending',
        'commission_reversed',
        'label',
      ],
      'LevelAListOut': ['items', 'next_cursor'],
      'LevelAItemOut': ['sequence_no', 'username', 'eligible_purchase_count', 'commission_earned', 'joined_at'],
      'LevelBListOut': ['items', 'next_cursor', 'total_count'],
      'CommissionListOut': ['items', 'next_cursor', 'label'],
      'CommissionOut': ['commission_id', 'referred_username', 'amount', 'status', 'created_at', 'status_at'],
      'MilestonesOut': ['completed_referrals', 'milestones', 'note'],
      'MilestoneOut': ['code', 'required_referrals', 'completed_referrals', 'reward', 'status'],
      'MilestoneClaimOut': ['claim_id', 'reward', 'note', 'status'],
      'RewardSummaryOut': ['today', 'total', 'label'],
      'RewardTotalsOut': ['purchase_rewards', 'confirmed_referral_commission', 'total_reward'],
      'RewardHistoryOut': ['items', 'next_cursor', 'promotional_bonus', 'label'],
      'RewardEntryOut': ['entry_id', 'entry_type', 'description', 'amount', 'order_id', 'created_at'],
      'PromotionalBonusOut': ['amount', 'state', 'description', 'granted_at'],
      'BehaviourSummaryOut': [
        'points',
        'points_display',
        'restricted',
        'restrictions',
        'open_cases',
        'rules_text',
        'rules_version',
      ],
      'OpenCaseOut': ['case_id', 'case_type', 'help_requested'],
      'BehaviourHistoryOut': ['items', 'next_cursor'],
      'BehaviourEventOut': [
        'rule_code',
        'description',
        'change',
        'points_before',
        'points_after',
        'order_id',
        'created_at',
      ],
      'HelpRequestOut': ['requested'],
      'BalanceRecordOut': ['side', 'category', 'remaining_shown', 'remaining_label', 'items', 'next_cursor', 'label'],
      'BalanceRecordEventOut': [
        'event_id',
        'category',
        'description',
        'signed_amount',
        'occurred_at',
        'remaining_selling_capacity',
      ],
      'SessionsOut': ['sessions'],
      'OrderListOut': ['items', 'next_cursor'],
      'OrderSummaryOut': ['order_id', 'title', 'amount', 'created_at', 'status'],
      'OrderOut': ['order_id', 'product_id'],
      // The review body the composer sends (the model forbids unknown fields).
      'ReviewIn': ['order_id', 'rating', 'text'],
    };
    for (final entry in used.entries) {
      expect(properties(entry.key).keys, containsAll(entry.value), reason: entry.key);
    }
    // Level B carries a masked username and nothing else: no amount can be shown (D-069).
    expect(properties('LevelBItemOut').keys, ['masked_username']);
    // Sessions expose no IP, token or device identifier.
    expect(
      properties('SessionOut').keys,
      unorderedEquals(['session_id', 'platform', 'app_version', 'created_at', 'last_seen_at', 'current']),
    );

    List<Object?> enumOf(String schema, String field) {
      final property = properties(schema)[field]! as Map<String, Object?>;
      final items = property['items'] as Map<String, Object?>?;
      return (items ?? property)['enum']! as List<Object?>;
    }

    expect(enumOf('ReferralCodeOut', 'status'), ReferralCodeStatus.values.map((s) => s.code));
    expect(enumOf('CommissionOut', 'status'), CommissionStatus.values.map((s) => s.code));
    expect(enumOf('MilestoneOut', 'status'), MilestoneStatus.values.map((s) => s.code));
    expect(enumOf('RewardEntryOut', 'entry_type'), RewardEntryType.values.map((t) => t.code));
    expect(enumOf('PromotionalBonusOut', 'state'), BonusState.values.map((s) => s.code));
    expect(enumOf('BehaviourSummaryOut', 'restrictions'), RestrictionSource.values.map((s) => s.code));
    expect(enumOf('OpenCaseOut', 'case_type'), CaseType.values.map((t) => t.code));
    expect(enumOf('BalanceRecordOut', 'side'), RecordSide.values.map((s) => s.code));
    expect(enumOf('BalanceRecordOut', 'category'), RecordCategory.values.map((c) => c.code));
    expect(RecordCategory.values.map((c) => c.code), containsAll(enumOf('BalanceRecordEventOut', 'category')));
  });

  test('every field Owned Things reads or sends exists in the committed contract, with the same enums (D-099)', () {
    final contract = jsonDecode(File('../backend/openapi/api-v1.json').readAsStringSync()) as Map<String, Object?>;
    final schemas = (contract['components']! as Map<String, Object?>)['schemas']! as Map<String, Object?>;
    Map<String, Object?> properties(String name) =>
        (schemas[name]! as Map<String, Object?>)['properties']! as Map<String, Object?>;
    const used = {
      'OwnedItemListOut': ['items', 'next_cursor', 'viewer'],
      'OwnedItemOut': [
        'license_id',
        'product_id',
        'title',
        'product_type',
        'access_status',
        'licence_status',
        'acquired_at',
        'can_open',
        'delivery_status',
      ],
      'ContentSessionOut': ['session_id', 'license_id', 'expires_at', 'files', 'viewer'],
      'ContentFileOut': ['index', 'mime_type', 'size_bytes', 'sha256', 'content_url'],
      'SyncAccessOut': ['license_id', 'access_status', 'licence_status', 'purge_required', 'checked_at'],
      'strading__licences__views__LicenceOut': [
        'license_id',
        'licence_type_code',
        'status',
        'issued_at',
        'resale_allowed',
        'transfer_allowed',
        'resale_eligible',
        'active_listing_id',
        'product_version_no',
      ],
      'OrderSummaryOut': ['settlement_status', 'license_id', 'licence_type_code', 'resale_eligible'],
      'CertificateGrantOut': ['certificate_url', 'expires_at'],
    };
    for (final entry in used.entries) {
      expect(properties(entry.key).keys, containsAll(entry.value), reason: entry.key);
    }
    // The receipt the app sends is exactly the model's fields (it forbids unknown ones).
    expect(properties('DeliveryReceiptIn').keys, unorderedEquals(['session_id', 'files']));
    expect(properties('DeliveredFileIn').keys, unorderedEquals(['index', 'sha256']));
    // Every exit route stays closed; offline viewing is the only permission (D-099).
    final viewer = properties('ViewerPolicyOut');
    expect(
      viewer.keys,
      unorderedEquals([
        'online_authorization_required',
        'offline_viewing_allowed',
        'screenshots_allowed',
        'screen_recording_allowed',
        'download_allowed',
        'share_allowed',
        'export_allowed',
        'open_with_allowed',
      ]),
    );
    expect((viewer['offline_viewing_allowed']! as Map<String, Object?>)['const'], isTrue);
    for (final closed in viewer.keys.where((k) => k != 'offline_viewing_allowed')) {
      expect((viewer[closed]! as Map<String, Object?>)['const'], isFalse, reason: closed);
    }

    List<Object?> enumOf(String schema, String field) =>
        (properties(schema)[field]! as Map<String, Object?>)['enum']! as List<Object?>;
    expect(enumOf('OwnedItemOut', 'access_status'), AccessStatus.values.map((s) => s.code));
    expect(enumOf('OwnedItemOut', 'licence_status'), LicenceStatus.values.map((s) => s.code));
    expect(enumOf('OwnedItemOut', 'delivery_status'), DeliveryStatus.values.map((s) => s.code));
    expect(enumOf('SyncAccessOut', 'access_status'), AccessStatus.values.map((s) => s.code));
    expect(enumOf('strading__licences__views__LicenceOut', 'status'), LicenceStatus.values.map((s) => s.code));
  });

  test('Owned Things writes only the delivery session, the receipt and the access sync; no resale', () {
    final send = RegExp(r"_api\.send\(\s*'(\w+)',\s*ApiPaths\.(\w+)");
    final calls = <String>{};
    for (final file in sources('lib/features/owned', {'.dart'})) {
      final text = file.readAsStringSync();
      calls.addAll(send.allMatches(text).map((m) => '${m.group(1)} ${m.group(2)}'));
      for (final banned in ['ApiPaths.listings', 'resale-preview', '/v1/listings', 'url_launcher', 'share_plus']) {
        expect(text.contains(banned), isFalse, reason: '${file.path} references $banned');
      }
    }
    expect(calls, {'POST openSession', 'POST deliveryReceipt', 'POST syncAccess'});
  });

  test('every field Customer Care reads or sends exists in the committed contract, with the same enums (D-078)', () {
    final contract = jsonDecode(File('../backend/openapi/api-v1.json').readAsStringSync()) as Map<String, Object?>;
    final schemas = (contract['components']! as Map<String, Object?>)['schemas']! as Map<String, Object?>;
    Map<String, Object?> properties(String name) =>
        (schemas[name]! as Map<String, Object?>)['properties']! as Map<String, Object?>;
    const read = {
      'TicketListOut': ['items', 'next_cursor'],
      'TicketOut': [
        'ticket_id',
        'category',
        'subject',
        'priority',
        'status',
        'related_order_id',
        'created_at',
        'updated_at',
        'last_message_at',
      ],
      'TicketDetailOut': ['ticket_id', 'category', 'subject', 'status', 'messages'],
      'MessageOut': ['message_id', 'author', 'body', 'edited', 'edited_at', 'created_at', 'attachments'],
      'AttachmentOut': ['attachment_id', 'content_type', 'size_bytes', 'status', 'rejection_reason'],
      'UploadOut': ['upload_id', 'method', 'signed_put_url', 'required_headers', 'expires_at'],
    };
    for (final entry in read.entries) {
      expect(properties(entry.key).keys, containsAll(entry.value), reason: entry.key);
    }
    // The bodies the app sends are within each model's fields (they forbid unknown ones);
    // priority, status and owner are never sent (D-078).
    expect(
      properties('TicketIn').keys,
      unorderedEquals(['category', 'subject', 'message', 'related_order_id', 'attachment_upload_ids']),
    );
    expect(properties('MessageIn').keys, unorderedEquals(['message', 'attachment_upload_ids']));
    expect(properties('FileIn').keys, unorderedEquals(['content_type', 'file_name', 'size_bytes']));
    expect((properties('TicketIn')['subject']! as Map<String, Object?>)['maxLength'], SupportLimits.subjectMax);
    expect((properties('TicketIn')['message']! as Map<String, Object?>)['maxLength'], SupportLimits.messageMax);
    expect(
      (properties('TicketIn')['attachment_upload_ids']! as Map<String, Object?>)['maxItems'],
      SupportLimits.attachmentsMax,
    );

    List<Object?> enumOf(String schema, String field) =>
        (properties(schema)[field]! as Map<String, Object?>)['enum']! as List<Object?>;
    expect(enumOf('TicketIn', 'category'), TicketCategory.values.map((c) => c.code));
    expect(enumOf('TicketOut', 'category'), TicketCategory.values.map((c) => c.code));
    expect(enumOf('TicketOut', 'status'), TicketStatus.values.map((s) => s.code));
    expect(enumOf('TicketOut', 'priority'), TicketPriority.values.map((p) => p.code));
    expect(enumOf('MessageOut', 'author'), MessageAuthor.values.map((a) => a.code));
    expect(enumOf('AttachmentOut', 'status'), AttachmentStatus.values.map((s) => s.code));
    // Direct ticket replies keep their own unread state (owner, C-8 amended for V1, D-102).
    expect(properties('ReplyStatusOut').keys, unorderedEquals(['has_unread_replies']));
    expect(properties('RepliesReadOut').keys, unorderedEquals(['ticket_id', 'has_unread_replies']));
  });

  test('Customer Care writes only tickets, messages, uploads and reply read state; no Message Box or refunds', () {
    final send = RegExp(r"_api\.send\(\s*'(\w+)',\s*ApiPaths\.(\w+)");
    final calls = <String>{};
    for (final file in sources('lib/features/support', {'.dart'})) {
      final text = file.readAsStringSync();
      calls.addAll(send.allMatches(text).map((m) => '${m.group(1)} ${m.group(2)}'));
      for (final banned in ['/v1/notifications', 'messageBox', '/v1/refunds']) {
        expect(text.contains(banned), isFalse, reason: '${file.path} references $banned');
      }
    }
    final repository = File('lib/features/support/data/support_repository.dart').readAsStringSync();
    for (final serverOnly in ["'priority'", "'status'", "'owner"]) {
      expect(repository.contains(serverOnly), isFalse, reason: 'the app never sends $serverOnly');
    }
    expect(calls, {
      'POST supportTickets',
      'POST ticketMessages',
      'POST supportAttachmentUploads',
      'POST ticketRepliesRead',
    });
  });

  test('every field the Message Box reads exists in the committed contract, with the same enums (D-078)', () {
    final contract = jsonDecode(File('../backend/openapi/api-v1.json').readAsStringSync()) as Map<String, Object?>;
    final schemas = (contract['components']! as Map<String, Object?>)['schemas']! as Map<String, Object?>;
    Map<String, Object?> properties(String name) =>
        (schemas[name]! as Map<String, Object?>)['properties']! as Map<String, Object?>;
    expect(properties('NotificationListOut').keys, containsAll(['items', 'unread_count', 'next_cursor']));
    expect(
      properties('NotificationOut').keys,
      containsAll([
        'notification_id',
        'kind',
        'category',
        'template_code',
        'title',
        'body',
        'target',
        'edited',
        'read',
        'created_at',
      ]),
    );
    expect(properties('TargetOut').keys, unorderedEquals(['type', 'id']));
    expect(properties('NotificationReadOut').keys, containsAll(['notification_id', 'read']));
    List<Object?> enumOf(String schema, String field) =>
        (properties(schema)[field]! as Map<String, Object?>)['enum']! as List<Object?>;
    expect(enumOf('NotificationOut', 'category'), NotificationCategory.values.map((c) => c.code));
    expect(enumOf('NotificationOut', 'kind'), NotificationKind.values.map((k) => k.code));
    expect(enumOf('TargetOut', 'type'), TargetType.values.map((t) => t.code));
    // The list takes one category at a time; there is no section filter in the contract
    // yet (C-8), so the app shows the full list and filters nothing on the device.
    final list = ((contract['paths']! as Map<String, Object?>)['/v1/notifications']! as Map<String, Object?>)['get']!;
    final parameters = [
      for (final p in (list as Map<String, Object?>)['parameters']! as List<Object?>) (p! as Map)['name'],
    ];
    expect(parameters, isNot(contains('section')));
  });

  test('the Message Box only reads and marks read; it never filters a page on the device', () {
    final send = RegExp(r"_api\.send\(\s*'(\w+)',\s*ApiPaths\.(\w+)");
    final calls = <String>{};
    for (final file in sources('lib/features/messages', {'.dart'})) {
      final text = file.readAsStringSync();
      calls.addAll(send.allMatches(text).map((m) => '${m.group(1)} ${m.group(2)}'));
      expect(text.contains("'category': "), isFalse, reason: '${file.path} filters by category');
      expect(RegExp(r'items\.where\(').hasMatch(text), isFalse, reason: '${file.path} filters a page locally');
    }
    expect(calls, {'POST notificationRead'});
  });

  test('TEAM and MY change nothing but the four supported actions; no ledger, order or admin writes', () {
    final send = RegExp(r"_api\.send\(\s*'(\w+)',\s*ApiPaths\.(\w+)");
    final calls = <String>{};
    for (final file in [
      ...sources('lib/features/team', {'.dart'}),
      ...sources('lib/features/my', {'.dart'}),
    ]) {
      final text = file.readAsStringSync();
      calls.addAll(send.allMatches(text).map((m) => '${m.group(1)} ${m.group(2)}'));
      for (final banned in ['evidence', 'payment-not-received', 'support/tickets', 'owned-items', 'refunds']) {
        expect(text.contains(banned), isFalse, reason: '${file.path} references $banned');
      }
    }
    expect(calls, {'POST milestoneClaim', 'POST behaviourHelpRequest', 'DELETE session', 'POST reviews'});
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

  test('an order is created from the listing and route only: no client price or status', () {
    final text = File('lib/features/orders/data/order_repository.dart').readAsStringSync();
    expect(text, contains("body: {'listing_id': listingId, 'payment_route': paymentRoute}"));
    for (final forbidden in ['price', 'verified', 'purchase_reward', 'status']) {
      expect(text.contains("'$forbidden'"), isFalse, reason: forbidden);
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

  test('the word "admin" never appears in user-visible app text (owner request #14)', () {
    // Owner, 2026-11-18: professional wording only ("STrading authority team", "STrading staff").
    // Only the configuration and network guards may name the staff API, and users never see them.
    const nonUi = {'app_config.dart', 'api_paths.dart'};
    final admin = RegExp(r'\badmins?\b', caseSensitive: false);
    final literals = [RegExp(r"'(?:[^'\\\n]|\\.)*'"), RegExp(r'"(?:[^"\\\n]|\\.)*"')];
    for (final file in sources('lib', {'.dart'})) {
      if (nonUi.contains(file.uri.pathSegments.last)) continue;
      final text = file.readAsStringSync();
      for (final literal in literals) {
        for (final match in literal.allMatches(text)) {
          expect(admin.hasMatch(match.group(0)!), isFalse, reason: '${file.path}: ${match.group(0)}');
        }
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
