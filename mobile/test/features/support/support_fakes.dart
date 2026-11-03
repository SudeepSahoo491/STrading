import 'package:strading/core/files/document_picker.dart';

import '../auth/auth_fakes.dart';
import '../sell/sell_fakes.dart' show bodyOf;
import '../team_my/team_my_fakes.dart';

/// Customer Care bodies shaped exactly like the consumer contract
/// (backend/openapi/api-v1.json: TicketOut, TicketDetailOut, MessageOut, AttachmentOut).
const String ticketA = 'TKT-AAAAAAAAAAAA';
const String ticketB = 'TKT-BBBBBBBBBBBB';
const String newTicketId = 'TKT-NNNNNNNNNNNN';

Map<String, Object?> ticketBody({
  String id = ticketA,
  String subject = 'Payment not showing',
  String category = 'PAYMENT',
  String status = 'AWAITING_USER',
}) => {
  'ticket_id': id,
  'category': category,
  'subject': subject,
  'priority': 'NORMAL',
  'status': status,
  'related_order_id': null,
  'related_case_id': null,
  'created_at': '2026-10-18T06:00:00Z',
  'updated_at': '2026-10-19T08:30:00Z',
  'last_message_at': '2026-10-19T08:30:00Z',
};

Map<String, Object?> attachmentBody({String status = 'ACCEPTED', String? reason, String type = 'image/png'}) => {
  'attachment_id': 'ATT-AAAAAAAAAAAA',
  'content_type': type,
  'size_bytes': 2048,
  'status': status,
  'rejection_reason': reason,
};

Map<String, Object?> messageBody(
  int n, {
  String author = 'USER',
  String body = 'I paid but the order still says verifying.',
  bool edited = false,
  List<Map<String, Object?>> attachments = const [],
}) => {
  'message_id': 'MSG-${'$n'.padLeft(12, '0')}',
  'author': author,
  'body': body,
  'edited': edited,
  'edited_at': edited ? '2026-10-19T09:00:00Z' : null,
  'created_at': '2026-10-19T0$n:00:00Z',
  'attachments': attachments,
};

Map<String, Object?> detailBody({
  String id = ticketA,
  String status = 'AWAITING_USER',
  String subject = 'Payment not showing',
  List<Map<String, Object?>>? messages,
}) => {
  ...ticketBody(id: id, status: status, subject: subject),
  'messages':
      messages ??
      [
        messageBody(1),
        messageBody(
          2,
          author: 'CUSTOMER_CARE',
          body: 'Thanks. Please share the payment screenshot.',
          edited: true,
          attachments: [attachmentBody(status: 'REJECTED', reason: 'TYPE_NOT_ALLOWED')],
        ),
      ],
};

Map<String, Object?> ticketPage(List<Map<String, Object?>> items, {String? next}) => {
  'items': items,
  'next_cursor': next,
};

Map<String, Object?> uploadTicket(int n) => {
  'upload_id': 'UPL-${'$n'.padLeft(12, '0')}',
  'method': 'PUT',
  'signed_put_url': 'http://10.0.2.2:4443/upload/$n?signature=redacted',
  'required_headers': {'content-type': 'image/png'},
  'expires_at': '2099-01-01T00:00:00Z',
};

/// TEAM/MY plus the Customer Care endpoints.
void support(
  FakeBackend backend, {
  List<Map<String, Object?>>? tickets,
  Map<String, Object?>? detail,
  Map<String, Object?>? account,
  bool unreadReplies = false,
  bool remainingAfterRead = false,
}) {
  teamMy(backend, account: account);
  backend.on('/v1/support/tickets', (request) {
    if (request.method == 'POST') {
      return ok(
        detailBody(id: newTicketId, status: 'OPEN', subject: bodyOf(request)['subject']! as String),
        status: 201,
      );
    }
    return ok(
      ticketPage(
        tickets ??
            [
              ticketBody(),
              ticketBody(id: ticketB, subject: 'Licence question', category: 'LICENCE', status: 'RESOLVED'),
            ],
      ),
    );
  });
  backend.on('/v1/support/tickets/$ticketA', (_) => ok(detail ?? detailBody()));
  backend.on(
    '/v1/support/tickets/$newTicketId',
    (_) => ok(detailBody(id: newTicketId, status: 'OPEN', subject: 'Reward missing')),
  );
  backend.on('/v1/support/tickets/$ticketA/messages', (request) {
    final sent = bodyOf(request)['message']! as String;
    return ok({
      ...detailBody(),
      'messages': [...(detailBody()['messages']! as List<Object?>), messageBody(3, body: sent)],
    }, status: 201);
  });
  backend.on('/v1/support/replies/unread', (_) => ok({'has_unread_replies': unreadReplies}));
  backend.on(
    '/v1/support/tickets/$ticketA/replies/read',
    (_) => ok({'ticket_id': ticketA, 'has_unread_replies': remainingAfterRead}),
  );
  var uploads = 0;
  backend.on('/v1/support/attachment-uploads', (_) => ok(uploadTicket(++uploads), status: 201));
}

PickedFile picked(String name, {String type = 'image/png', int size = 2048}) => PickedFile(
  path: '/data/user/0/com.strading.app/cache/picked/$name',
  name: name,
  sizeBytes: size,
  contentType: type,
);
