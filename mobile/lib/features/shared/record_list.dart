/// Parts shared by the TEAM and MY sub-pages (state spec §1, §2): the sub-page frame
/// with the offline banner, pull to refresh and infinite scroll, the async pattern of a
/// paged list inside one list group, the page width, and the wording for account
/// actions.
library;

import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:material_symbols_icons/symbols.dart';

import '../../core/network/api_failure.dart';
import '../../core/network/connectivity.dart';
import '../../design/design.dart';
import 'loading.dart';
import 'screen_parts.dart';
import 'status_display.dart';

/// The page body's side margin: a centred column on wide screens.
double recordSideMargin(BuildContext context) {
  final width = MediaQuery.sizeOf(context).width;
  return math.max(Space.pageMargin(width), (width - 640) / 2);
}

/// A TEAM or MY sub-page: the back bar, the offline banner, pull to refresh, the
/// reconnect refresh and the "near the end" paging hook. [header] always renders (the
/// screen frame, for example tabs and chips); [children] are replaced by the offline
/// state while the device is offline.
class RecordPage extends ConsumerWidget {
  const RecordPage({
    required this.title,
    required this.fallback,
    required this.onRefresh,
    required this.children,
    this.header = const [],
    this.onNearEnd,
    this.needsConnection = true,
    super.key,
  });

  final String title;

  /// Where Back goes when there is nothing to pop (the tab root).
  final String fallback;
  final Future<void> Function() onRefresh;
  final List<Widget> header;
  final List<Widget> children;
  final VoidCallback? onNearEnd;

  /// False for pages built only from the signed-in account or fixed text, which stay
  /// readable offline.
  final bool needsConnection;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final offline = needsConnection && ref.watch(connectivityProvider) == ConnectivityStatus.offline;
    final side = recordSideMargin(context);
    return ClayScope(
      child: Scaffold(
        appBar: StSubPageTopBar(
          title: title,
          leadingIcon: Symbols.arrow_back_rounded,
          leadingLabel: 'Back',
          onLeading: () => context.canPop() ? context.pop() : context.go(fallback),
        ),
        body: ReconnectRefresher(
          onReconnect: onRefresh,
          child: RefreshIndicator(
            onRefresh: onRefresh,
            child: NotificationListener<ScrollNotification>(
              onNotification: (n) => onNearEnd == null ? false : nearEnd(n, onNearEnd!),
              child: ListView(
                physics: const AlwaysScrollableScrollPhysics(),
                padding: EdgeInsets.fromLTRB(side, Space.s2, side, Space.s8),
                children: [
                  const OfflineBanner(),
                  ...header,
                  if (offline) StOfflineState(onRetry: onRefresh) else ...children,
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}

/// The failure body of a section: offline or error, both with Retry (state spec §1, §2).
Widget failureState(ApiFailure failure, VoidCallback onRetry) => FailureText.isOffline(failure)
    ? StOfflineState(onRetry: onRetry)
    : StErrorState(onRetry: onRetry, message: FailureText.of(failure));

/// A paged list's async pattern (state spec §1): skeleton, error or offline with Retry,
/// the empty state, or the rows in one subtle-clay list group with the "load more" row.
class PagedRecords<T> extends StatelessWidget {
  const PagedRecords({
    required this.state,
    required this.onRetry,
    required this.onLoadMore,
    required this.empty,
    required this.row,
    this.grouped = true,
    super.key,
  });

  final PagedState<T, Object?> state;
  final VoidCallback onRetry;
  final VoidCallback onLoadMore;
  final Widget empty;
  final Widget Function(T item) row;

  /// Rows sit in one subtle-clay list group; false keeps them flat (the Balance Record
  /// is a record, not a card, screen spec §0).
  final bool grouped;

  @override
  Widget build(BuildContext context) {
    final failure = state.failure;
    if (state.phase == LoadPhase.failed && failure != null) return failureState(failure, onRetry);
    if (state.phase == LoadPhase.loading) return const DelayedSkeleton(child: SkeletonRows());
    if (state.isEmpty) return empty;
    final rows = Column(
      children: [
        for (var i = 0; i < state.items.length; i++) ...[
          if (i > 0) Divider(indent: grouped ? Space.s4 : 0, endIndent: grouped ? Space.s4 : 0),
          row(state.items[i]),
        ],
      ],
    );
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        if (grouped) StCard(padding: EdgeInsets.zero, child: rows) else rows,
        LoadMoreRow(loading: state.loadingMore, failed: state.moreFailure != null, onRetry: onLoadMore),
      ],
    );
  }
}

/// A section heading inside a page.
class SectionHeading extends StatelessWidget {
  const SectionHeading(this.text, {super.key});

  final String text;

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.only(top: Space.s6, bottom: Space.s2),
    child: Semantics(
      container: true,
      header: true,
      child: Text(text, style: AppType.titleM.copyWith(color: AppColors.of(context).textPrimary)),
    ),
  );
}

/// A paragraph that is its own accessibility node (read in place, never merged).
class NoteText extends StatelessWidget {
  const NoteText(this.data, {this.style, super.key});

  final String data;
  final TextStyle? style;

  @override
  Widget build(BuildContext context) => Semantics(
    container: true,
    child: Text(data, style: style ?? AppType.bodyS.copyWith(color: AppColors.of(context).textSecondary)),
  );
}

/// Wording for the account actions in TEAM and MY (state spec §12). Documented server
/// answers keep their safe message; anything else is generic.
abstract final class AccountText {
  static const String restricted = 'This is paused while your account is restricted.';
  static const String changed = 'This changed while you were here.';

  static String of(ApiFailure failure) => switch (failure.kind) {
    ApiFailureKind.accountRestricted => restricted,
    ApiFailureKind.idempotencyKeyReused => changed,
    _ => FailureText.of(failure),
  };
}
