/// Customer Care state (Riverpod, D-090), scoped to the signed-in account
/// (`accountScopeProvider`), so a new account starts empty.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../../core/providers.dart';
import '../../shared/account_scope.dart';
import '../../shared/loading.dart';
import '../../shared/resume_refresh.dart';
import '../data/support_models.dart';
import '../data/support_repository.dart';

final supportRepositoryProvider = Provider<SupportRepository>((ref) => SupportRepository(ref.watch(apiClientProvider)));

class TicketsNotifier extends PagedNotifier<Ticket, Null> {
  @override
  bool prepare() => ref.watch(accountScopeProvider) != null;

  @override
  Future<PageOf<Ticket, Null>> fetchPage(String? cursor) => ref.read(supportRepositoryProvider).tickets(cursor);
}

/// The caller's own tickets, newest first (the server's order).
final ticketsProvider = NotifierProvider.autoDispose<TicketsNotifier, PagedState<Ticket, Null>>(TicketsNotifier.new);

class TicketDetailNotifier extends LoadNotifier<TicketDetail> {
  TicketDetailNotifier(this.ticketId);

  final String ticketId;

  @override
  bool prepare() => ref.watch(accountScopeProvider) != null;

  @override
  Future<TicketDetail> fetch() => ref.read(supportRepositoryProvider).ticket(ticketId);

  /// The thread the server answered after a message was posted.
  void show(TicketDetail detail) => state = Loadable(phase: LoadPhase.ready, value: detail);
}

/// Whether a staff reply in the user's own tickets is still unread: Customer Care's dot on
/// MY (owner, C-8 amended for V1, D-102). Always the server's answer: read when the account
/// starts, on resume, on reconnect, and from the acknowledgement after a thread was shown.
class ReplyStatusNotifier extends LoadNotifier<bool> {
  @override
  bool prepare() => ref.watch(accountScopeProvider) != null;

  @override
  Loadable<bool> build() {
    final initial = super.build();
    if (ref.read(accountScopeProvider) != null) refreshOnResumeAndReconnect(ref, refresh);
    return initial;
  }

  @override
  Future<bool> fetch() => ref.read(supportRepositoryProvider).hasUnreadReplies();

  /// The server's answer after replies were marked read.
  void serverStatus(bool hasUnread) => state = Loadable(phase: LoadPhase.ready, value: hasUnread);
}

final replyStatusProvider = NotifierProvider<ReplyStatusNotifier, Loadable<bool>>(ReplyStatusNotifier.new);

final ticketDetailProvider = NotifierProvider.autoDispose.family<TicketDetailNotifier, Loadable<TicketDetail>, String>(
  TicketDetailNotifier.new,
);

/// The Telegram link and the tutorial (D-155). Read when Home or Customer Care opens, on resume
/// and on reconnect, so what the Super Admin changes reaches the app without an update.
class HelpResourcesNotifier extends LoadNotifier<HelpResources> {
  @override
  bool prepare() {
    final ready = ref.watch(accountScopeProvider) != null;
    if (ready) refreshOnResumeAndReconnect(ref, refresh);
    return ready;
  }

  @override
  Future<HelpResources> fetch() => ref.read(supportRepositoryProvider).helpResources();
}

final helpResourcesProvider = NotifierProvider.autoDispose<HelpResourcesNotifier, Loadable<HelpResources>>(
  HelpResourcesNotifier.new,
);
