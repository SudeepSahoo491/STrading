/// Customer Care state (Riverpod, D-090), scoped to the signed-in account
/// (`accountScopeProvider`), so a new account starts empty.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../../core/providers.dart';
import '../../shared/account_scope.dart';
import '../../shared/loading.dart';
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

final ticketDetailProvider = NotifierProvider.autoDispose.family<TicketDetailNotifier, Loadable<TicketDetail>, String>(
  TicketDetailNotifier.new,
);
