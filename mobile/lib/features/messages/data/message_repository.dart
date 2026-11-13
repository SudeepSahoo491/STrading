/// Message Box calls (API_CONTRACT §11): the caller's own messages, newest first with
/// cursor paging and the unread count, and marking one message read (idempotent on the
/// server). The list is never filtered on the client: a section needs the server filter
/// that C-8 asks for (still to be specified).
library;

import '../../../core/network/api_client.dart';
import '../../../core/network/api_paths.dart';
import '../../../core/network/json_fields.dart';
import '../../shared/loading.dart';
import 'message_models.dart';

class MessageRepository {
  MessageRepository(this._api);

  final ApiClient _api;

  static const int pageSize = 20;

  Future<PageOf<InboxItem, InboxMeta>> page(String? cursor) async {
    final json = (await _api.get(ApiPaths.notifications, query: {'limit': '$pageSize', 'cursor': ?cursor})).object;
    return PageOf(
      items: [for (final item in json.list('items')) InboxItem.fromJson(item)],
      nextCursor: json.optStr('next_cursor'),
      meta: InboxMeta(unreadCount: json.integer('unread_count')),
    );
  }

  /// The server's unread count, from the smallest page.
  Future<int> unreadCount() async =>
      (await _api.get(ApiPaths.notifications, query: {'limit': '1'})).object.integer('unread_count');

  /// True once the server confirmed the message read.
  Future<bool> markRead(String notificationId) async {
    final json = (await _api.send('POST', ApiPaths.notificationRead(notificationId))).object;
    if (json.str('notification_id') != notificationId) malformedResponse();
    return json.flag('read');
  }
}
