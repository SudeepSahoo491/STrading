/// The Message Box (UI_SPEC §11; screen spec §2.2; state spec §11; D-078), shaped exactly
/// like the consumer contract (`NotificationListOut`, `NotificationOut`, `TargetOut`,
/// `NotificationReadOut`). Texts come from the server's template catalogue; the app never
/// composes them. A known enum keeps its type; a value the contract does not list is a
/// protocol failure for the whole page, never a guess.
library;

import '../../../core/network/json_fields.dart';

T _enum<T>(List<T> values, String Function(T) code, String value) =>
    values.firstWhere((v) => code(v) == value, orElse: malformedResponse);

enum NotificationCategory {
  order('ORDER'),
  payment('PAYMENT'),
  reward('REWARD'),
  behaviour('BEHAVIOUR'),
  report('REPORT'),
  support('SUPPORT'),
  security('SECURITY'),
  listing('LISTING'),
  account('ACCOUNT'),
  refund('REFUND'),
  alert('ALERT'),
  announcement('ANNOUNCEMENT');

  const NotificationCategory(this.code);

  final String code;

  static NotificationCategory of(String code) => _enum(values, (c) => c.code, code);
}

enum NotificationKind {
  system('SYSTEM'),
  alert('ALERT'),
  announcement('ANNOUNCEMENT');

  const NotificationKind(this.code);

  final String code;

  static NotificationKind of(String code) => _enum(values, (k) => k.code, code);
}

enum TargetType {
  order('ORDER'),
  listing('LISTING'),
  product('PRODUCT'),
  ticket('TICKET'),
  report('REPORT'),
  caseFile('CASE'),
  refund('REFUND'),
  review('REVIEW'),

  /// "You have claimed …" (owner D-124): opens the bonus rule book, not a screen.
  bonusRules('BONUS_RULES');

  const TargetType(this.code);

  final String code;

  static TargetType of(String code) => _enum(values, (t) => t.code, code);
}

/// `TargetOut`: what the message is about. The ID is only data; where it may lead is
/// decided by the app's own route table (`messageDestination`).
class NotificationTarget {
  const NotificationTarget({required this.type, required this.id});

  factory NotificationTarget.fromJson(Object? value) {
    final json = asJsonObject(value);
    return NotificationTarget(type: TargetType.of(json.str('type')), id: json.str('id'));
  }

  final TargetType type;
  final String id;
}

/// `NotificationOut`.
class InboxItem {
  const InboxItem({
    required this.notificationId,
    required this.kind,
    required this.category,
    required this.templateCode,
    required this.title,
    required this.body,
    required this.target,
    required this.edited,
    required this.read,
    required this.createdAt,
  });

  factory InboxItem.fromJson(Object? value) {
    final json = asJsonObject(value);
    final target = json['target'];
    return InboxItem(
      notificationId: json.str('notification_id'),
      kind: NotificationKind.of(json.str('kind')),
      category: NotificationCategory.of(json.str('category')),
      templateCode: json.str('template_code'),
      title: json.str('title'),
      body: json.str('body'),
      target: target == null ? null : NotificationTarget.fromJson(target),
      edited: json.flag('edited'),
      read: json.flag('read'),
      createdAt: json.time('created_at'),
    );
  }

  final String notificationId;
  final NotificationKind kind;
  final NotificationCategory category;
  final String templateCode;
  final String title;
  final String body;
  final NotificationTarget? target;
  final bool edited;
  final bool read;
  final DateTime createdAt;

  /// The same message after the server confirmed it read.
  InboxItem asRead() => InboxItem(
    notificationId: notificationId,
    kind: kind,
    category: category,
    templateCode: templateCode,
    title: title,
    body: body,
    target: target,
    edited: edited,
    read: true,
    createdAt: createdAt,
  );
}

/// The page metadata: the server's count of all unread messages.
class InboxMeta {
  const InboxMeta({required this.unreadCount});

  final int unreadCount;
}
