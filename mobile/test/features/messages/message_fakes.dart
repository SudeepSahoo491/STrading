import '../auth/auth_fakes.dart';
import '../support/support_fakes.dart';

/// Message Box bodies shaped exactly like the consumer contract
/// (backend/openapi/api-v1.json: NotificationListOut, NotificationOut, TargetOut).
Map<String, Object?> notificationBody(
  int n, {
  String kind = 'SYSTEM',
  String category = 'PAYMENT',
  String template = 'PAYMENT_VERIFIED',
  String title = 'Payment verified',
  String body = 'Your payment for the order was verified.',
  Map<String, Object?>? target = const {'type': 'ORDER', 'id': 'ORD-AAAAAAAAAAAA'},
  bool read = false,
  bool edited = false,
}) => {
  'notification_id': 'NTF-${'$n'.padLeft(12, '0')}',
  'kind': kind,
  'category': category,
  'template_code': template,
  'title': title,
  'body': body,
  'target': target,
  'edited': edited,
  'read': read,
  'read_only': true,
  'created_at': '2026-10-20T${(10 - n % 10).toString().padLeft(2, '0')}:00:00Z',
};

/// A system-generated support alert that points at a ticket. It is not a direct staff reply
/// (those never reach the Message Box, D-102), so it stays a Message Box row.
Map<String, Object?> supportAlert(int n, {bool read = false}) => notificationBody(
  n,
  kind: 'ALERT',
  category: 'SUPPORT',
  template: 'ADMIN_ALERT',
  title: 'Evidence requested',
  body: 'Customer Care asks for the payment screenshot in your ticket.',
  target: const {'type': 'TICKET', 'id': ticketA},
  read: read,
);

Map<String, Object?> inboxPage(List<Map<String, Object?>> items, {int unread = 0, String? next}) => {
  'items': items,
  'unread_count': unread,
  'next_cursor': next,
};

/// Support (and TEAM/MY) plus the Message Box endpoints. `GET /v1/notifications?limit=1`
/// is the badge's count; other pages answer [items].
void messages(
  FakeBackend backend, {
  List<Map<String, Object?>>? items,
  int unread = 2,
  Map<String, Object?>? account,
  bool unreadReplies = false,
}) {
  support(backend, account: account, unreadReplies: unreadReplies);
  backend.on('/v1/notifications', (request) {
    if (request.url.queryParameters['limit'] == '1') return ok(inboxPage([], unread: unread));
    return ok(inboxPage(items ?? [notificationBody(1), notificationBody(2, read: true, target: null)], unread: unread));
  });
}
