/// Customer Care (UI_SPEC §9; screen spec §8.14; D-078), shaped exactly like the consumer
/// contract (`TicketOut`, `TicketDetailOut`, `MessageOut`, `AttachmentOut`). The server
/// decides every status and priority; users never choose either. An unknown enum value is
/// a protocol failure, never a guess.
library;

import '../../../core/network/json_fields.dart';

T _enum<T>(List<T> values, String Function(T) code, String value) =>
    values.firstWhere((v) => code(v) == value, orElse: malformedResponse);

/// The ten §32 categories with the UI_SPEC §9 wording.
enum TicketCategory {
  payment('PAYMENT', 'Payment'),
  purchase('PURCHASE', 'Purchase'),
  sale('SALE', 'Sale'),
  reward('REWARD', 'Reward'),
  commission('COMMISSION', 'Commission'),
  licence('LICENCE', 'Licence'),
  copyright('COPYRIGHT', 'Copyright'),
  fraud('FRAUD', 'Fraud'),
  account('ACCOUNT', 'Account'),
  other('OTHER', 'Other');

  const TicketCategory(this.code, this.label);

  final String code;
  final String label;

  static TicketCategory of(String code) => _enum(values, (c) => c.code, code);
}

enum TicketStatus {
  open('OPEN'),
  inProgress('IN_PROGRESS'),
  awaitingUser('AWAITING_USER'),
  resolved('RESOLVED'),
  closed('CLOSED');

  const TicketStatus(this.code);

  final String code;

  static TicketStatus of(String code) => _enum(values, (s) => s.code, code);
}

/// Read only: the server sets it and the app never shows or sends it (D-078).
enum TicketPriority {
  low('LOW'),
  normal('NORMAL'),
  high('HIGH'),
  urgent('URGENT');

  const TicketPriority(this.code);

  final String code;

  static TicketPriority of(String code) => _enum(values, (p) => p.code, code);
}

enum MessageAuthor {
  user('USER'),
  customerCare('CUSTOMER_CARE');

  const MessageAuthor(this.code);

  final String code;

  static MessageAuthor of(String code) => _enum(values, (a) => a.code, code);
}

enum AttachmentStatus {
  processing('PROCESSING'),
  accepted('ACCEPTED'),
  rejected('REJECTED');

  const AttachmentStatus(this.code);

  final String code;

  static AttachmentStatus of(String code) => _enum(values, (s) => s.code, code);
}

/// `TicketOut`: one row of the ticket list.
class Ticket {
  const Ticket({
    required this.ticketId,
    required this.category,
    required this.subject,
    required this.status,
    required this.priority,
    required this.relatedOrderId,
    required this.createdAt,
    required this.updatedAt,
    required this.lastMessageAt,
  });

  factory Ticket.fromJson(Object? value) {
    final json = asJsonObject(value);
    return Ticket(
      ticketId: json.str('ticket_id'),
      category: TicketCategory.of(json.str('category')),
      subject: json.str('subject'),
      status: TicketStatus.of(json.str('status')),
      priority: TicketPriority.of(json.str('priority')),
      relatedOrderId: json.optStr('related_order_id'),
      createdAt: json.time('created_at'),
      updatedAt: json.time('updated_at'),
      lastMessageAt: json.time('last_message_at'),
    );
  }

  final String ticketId;
  final TicketCategory category;
  final String subject;
  final TicketStatus status;
  final TicketPriority priority;
  final String? relatedOrderId;
  final DateTime createdAt;
  final DateTime updatedAt;
  final DateTime lastMessageAt;
}

/// `AttachmentOut`: metadata and the processing status only, never a file URL (D-078).
class SupportAttachment {
  const SupportAttachment({
    required this.attachmentId,
    required this.contentType,
    required this.sizeBytes,
    required this.status,
    required this.rejectionReason,
  });

  factory SupportAttachment.fromJson(Object? value) {
    final json = asJsonObject(value);
    return SupportAttachment(
      attachmentId: json.str('attachment_id'),
      contentType: json.str('content_type'),
      sizeBytes: json.integer('size_bytes'),
      status: AttachmentStatus.of(json.str('status')),
      rejectionReason: json.optStr('rejection_reason'),
    );
  }

  final String attachmentId;
  final String contentType;
  final int sizeBytes;
  final AttachmentStatus status;
  final String? rejectionReason;
}

/// `MessageOut`: the latest revision of one message (D-010).
class SupportMessage {
  const SupportMessage({
    required this.messageId,
    required this.author,
    required this.body,
    required this.edited,
    required this.editedAt,
    required this.createdAt,
    required this.attachments,
  });

  factory SupportMessage.fromJson(Object? value) {
    final json = asJsonObject(value);
    return SupportMessage(
      messageId: json.str('message_id'),
      author: MessageAuthor.of(json.str('author')),
      body: json.str('body'),
      edited: json.flag('edited'),
      editedAt: json.optTime('edited_at'),
      createdAt: json.time('created_at'),
      attachments: [for (final a in json.list('attachments')) SupportAttachment.fromJson(a)],
    );
  }

  final String messageId;
  final MessageAuthor author;
  final String body;
  final bool edited;
  final DateTime? editedAt;
  final DateTime createdAt;
  final List<SupportAttachment> attachments;
}

/// `TicketDetailOut`: the ticket and its whole thread.
class TicketDetail {
  const TicketDetail({required this.ticket, required this.messages});

  factory TicketDetail.fromJson(Object? value) {
    final json = asJsonObject(value);
    return TicketDetail(
      ticket: Ticket.fromJson(json),
      messages: [for (final m in json.list('messages')) SupportMessage.fromJson(m)],
    );
  }

  final Ticket ticket;
  final List<SupportMessage> messages;

  /// A closed ticket takes no new message; the server answers 409 (API_CONTRACT).
  bool get acceptsMessages => ticket.status != TicketStatus.closed;
}

/// The contract's limits for what the user types (`TicketIn`, `MessageIn`).
abstract final class SupportLimits {
  static const int subjectMax = 120;
  static const int messageMax = 4000;
  static const int attachmentsMax = 5;
}

/// One tutorial slot (D-155): a heading with an optional text and an optional short-lived link
/// to play its video (at least one of the two).
class TutorialItem {
  const TutorialItem({required this.slot, required this.heading, this.body, this.videoUrl});

  factory TutorialItem.fromJson(Object? value) {
    final json = asJsonObject(value);
    return TutorialItem(
      slot: json.integer('slot'),
      heading: json.str('heading'),
      body: json.optStr('body'),
      videoUrl: json.optStr('video_url'),
    );
  }

  final int slot;
  final String heading;
  final String? body;
  final String? videoUrl;
}

/// `GET /v1/support/help-resources` (D-155): the Telegram link and the tutorial. The content
/// version changes whenever the Super Admin changes the tutorial (the unread dot).
class HelpResources {
  const HelpResources({required this.communityUrl, required this.tutorials, this.contentVersion});

  factory HelpResources.fromJson(Object? value) {
    final json = asJsonObject(value);
    return HelpResources(
      communityUrl: json.str('community_url'),
      tutorials: [for (final item in json.list('tutorials')) TutorialItem.fromJson(item)],
      contentVersion: json.optStr('content_version'),
    );
  }

  final String communityUrl;
  final List<TutorialItem> tutorials;
  final String? contentVersion;
}
