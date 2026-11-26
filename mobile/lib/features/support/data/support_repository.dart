/// Customer Care calls (API_CONTRACT §"Support"; D-078, D-079): the own ticket list, one
/// thread, a new ticket, a message on a ticket and the signed attachment upload. Every
/// mutation carries an `Idempotency-Key`; the caller keeps one key per user action and
/// re-sends it on a retry. Nothing here reports success before the server's answer.
library;

import '../../../core/files/file_uploader.dart';
import '../../../core/network/api_client.dart';
import '../../../core/network/api_paths.dart';
import '../../../core/network/idempotency.dart';
import '../../../core/network/json_fields.dart';
import '../../shared/loading.dart';
import 'support_models.dart';

class SupportRepository {
  SupportRepository(this._api);

  final ApiClient _api;

  static const int pageSize = 20;

  Future<PageOf<Ticket, Null>> tickets(String? cursor) async {
    final json = (await _api.get(ApiPaths.supportTickets, query: {'limit': '$pageSize', 'cursor': ?cursor})).object;
    return PageOf(
      items: [for (final item in json.list('items')) Ticket.fromJson(item)],
      nextCursor: json.optStr('next_cursor'),
    );
  }

  /// The Telegram link and the tutorial videos (D-155); each video link expires after an hour.
  Future<HelpResources> helpResources() async =>
      HelpResources.fromJson((await _api.get(ApiPaths.supportHelpResources)).data);

  Future<TicketDetail> ticket(String ticketId) async =>
      TicketDetail.fromJson((await _api.get(ApiPaths.ticket(ticketId))).data);

  /// `POST /v1/support/tickets`: the server answers the created ticket with its thread.
  Future<TicketDetail> create({
    required TicketCategory category,
    required String subject,
    required String message,
    required List<String> uploadIds,
    required IdempotentAction action,
    String? relatedOrderId,
  }) async {
    final response = await _api.send(
      'POST',
      ApiPaths.supportTickets,
      body: {
        'related_order_id': ?relatedOrderId,
        'category': category.code,
        'subject': subject,
        'message': message,
        'attachment_upload_ids': uploadIds,
      },
      action: action,
    );
    return TicketDetail.fromJson(response.data);
  }

  /// `POST /v1/support/tickets/{id}/messages`: the server answers the updated thread.
  Future<TicketDetail> postMessage(
    String ticketId, {
    required String message,
    required List<String> uploadIds,
    required IdempotentAction action,
  }) async {
    final response = await _api.send(
      'POST',
      ApiPaths.ticketMessages(ticketId),
      body: {'message': message, 'attachment_upload_ids': uploadIds},
      action: action,
    );
    return TicketDetail.fromJson(response.data);
  }

  /// Whether a staff reply in the caller's own tickets is still unread (D-102).
  Future<bool> hasUnreadReplies() async =>
      (await _api.get(ApiPaths.supportReplyStatus)).object.flag('has_unread_replies');

  /// Marks the staff replies of the caller's ticket read, after its conversation was shown;
  /// returns whether unread replies remain in other tickets (D-102).
  Future<bool> markRepliesRead(String ticketId) async {
    final json = (await _api.send('POST', ApiPaths.ticketRepliesRead(ticketId))).object;
    if (json.str('ticket_id') != ticketId) malformedResponse();
    return json.flag('has_unread_replies');
  }

  /// A signed upload for one attachment (`FileIn` → `UploadOut`).
  Future<UploadTicket> attachmentUpload({
    required String fileName,
    required String contentType,
    required int sizeBytes,
    required IdempotentAction action,
  }) async {
    final response = await _api.send(
      'POST',
      ApiPaths.supportAttachmentUploads,
      body: {'content_type': contentType, 'file_name': fileName, 'size_bytes': sizeBytes},
      action: action,
    );
    return UploadTicket.fromJson(response.data);
  }
}
