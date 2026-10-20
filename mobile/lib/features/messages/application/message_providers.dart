/// Message Box state (Riverpod, D-090), scoped to the signed-in account.
///
/// * The inbox is the server's list, newest first, cursor paged and deduplicated by
///   notification ID. A message becomes read only after `POST …/read` confirmed it.
/// * A staff reply inside the user's own ticket is not a Message Box item (owner, C-8
///   amended for V1, D-102): the server neither lists nor counts it here; Customer Care
///   shows it with its own dot.
/// * The unread count is always the server's `unread_count`: read when the account starts,
///   when the app returns to the foreground, when the connection returns, after a page
///   loads and after a message was confirmed read. No timer polls it and nothing is
///   decremented before the server answers.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../../core/network/api_failure.dart';
import '../../../core/providers.dart';
import '../../shared/account_scope.dart';
import '../../shared/loading.dart';
import '../../shared/resume_refresh.dart';
import '../data/message_models.dart';
import '../data/message_repository.dart';

final messageRepositoryProvider = Provider<MessageRepository>((ref) => MessageRepository(ref.watch(apiClientProvider)));

class InboxNotifier extends PagedNotifier<InboxItem, InboxMeta> {
  @override
  bool prepare() => ref.watch(accountScopeProvider) != null;

  @override
  Object? keyOf(InboxItem item) => item.notificationId;

  @override
  Future<PageOf<InboxItem, InboxMeta>> fetchPage(String? cursor) async {
    final page = await ref.read(messageRepositoryProvider).page(cursor);
    final meta = page.meta;
    if (meta != null) ref.read(unreadCountProvider.notifier).serverCount(meta.unreadCount);
    return page;
  }

  /// Applies the server's confirmation that [notificationId] is read.
  void confirmedRead(String notificationId) {
    state = state.copyWith(
      items: [for (final item in state.items) item.notificationId == notificationId ? item.asRead() : item],
    );
  }
}

final inboxProvider = NotifierProvider.autoDispose<InboxNotifier, PagedState<InboxItem, InboxMeta>>(InboxNotifier.new);

class UnreadCountNotifier extends LoadNotifier<int> {
  @override
  bool prepare() => ref.watch(accountScopeProvider) != null;

  @override
  Loadable<int> build() {
    final initial = super.build();
    if (ref.read(accountScopeProvider) == null) return initial;
    refreshOnResumeAndReconnect(ref, refresh);
    return initial;
  }

  @override
  Future<int> fetch() => ref.read(messageRepositoryProvider).unreadCount();

  /// A count the server returned with another answer (an inbox page).
  void serverCount(int count) => state = Loadable(phase: LoadPhase.ready, value: count);
}

final unreadCountProvider = NotifierProvider<UnreadCountNotifier, Loadable<int>>(UnreadCountNotifier.new);

/// Marks [item] read on the server; the row and the count change only after it confirmed.
/// A failure leaves the message unread, so it can still be found and opened again.
Future<bool> markMessageRead(WidgetRef ref, InboxItem item) async {
  if (item.read) return true;
  try {
    final read = await ref.read(messageRepositoryProvider).markRead(item.notificationId);
    if (!read) return false;
    ref.read(inboxProvider.notifier).confirmedRead(item.notificationId);
    await ref.read(unreadCountProvider.notifier).refresh();
    return true;
  } on ApiFailure {
    return false;
  }
}
