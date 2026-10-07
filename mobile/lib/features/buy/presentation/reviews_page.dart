/// The full reviews list (screen spec §4.3): the server's average and count, then the
/// reviews (stars, masked name, date, text) with cursor paging. Posting a review
/// belongs to a completed purchase in MY (screen spec §8.16), not to BUY.
library;

import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:material_symbols_icons/symbols.dart';

import '../../../app/routes.dart';
import '../../../core/format/display_format.dart';
import '../../../core/network/api_paths.dart';
import '../../../design/design.dart';
import '../../shared/loading.dart';
import '../../shared/screen_parts.dart';
import '../../shared/status_display.dart';
import '../application/buy_providers.dart';
import 'product_detail_page.dart';

class ReviewsPage extends ConsumerWidget {
  const ReviewsPage({required this.productId, super.key});

  final String productId;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final width = MediaQuery.sizeOf(context).width;
    final side = math.max(Space.pageMargin(width), (width - 640) / 2);
    final valid = ApiPaths.publicId.hasMatch(productId);
    return ClayScope(
      child: Scaffold(
        appBar: StSubPageTopBar(
          title: 'Reviews',
          leadingIcon: Symbols.arrow_back_rounded,
          leadingLabel: 'Back',
          onLeading: () => context.canPop() ? context.pop() : context.go(Routes.buy),
        ),
        body: valid
            ? _ReviewsList(productId: productId, side: side)
            : const StStateBlock(motif: SpotMotif.error, title: FailureText.notAvailable, message: ''),
      ),
    );
  }
}

class _ReviewsList extends ConsumerWidget {
  const _ReviewsList({required this.productId, required this.side});

  final String productId;
  final double side;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final state = ref.watch(reviewsProvider(productId));
    final notifier = ref.read(reviewsProvider(productId).notifier);
    final failure = state.failure;
    final Widget content;
    if (state.phase == LoadPhase.failed && failure != null) {
      content = FailureText.isOffline(failure)
          ? StOfflineState(onRetry: notifier.refresh)
          : StErrorState(onRetry: notifier.refresh, message: FailureText.of(failure));
    } else if (state.phase == LoadPhase.loading) {
      content = const DelayedSkeleton(child: SkeletonRows());
    } else if (state.items.isEmpty) {
      content = const StStateBlock(
        motif: SpotMotif.seal,
        title: 'No reviews yet',
        message: 'Reviews from buyers appear here.',
      );
    } else {
      content = Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (state.meta != null) ReviewSummaryLine(summary: state.meta!),
          const SizedBox(height: Space.s2),
          for (var i = 0; i < state.items.length; i++) ...[
            if (i > 0) const Divider(),
            StReviewItem(
              rating: state.items[i].rating,
              reviewer: state.items[i].reviewer,
              date: formatDate(state.items[i].createdAt),
              text: state.items[i].text,
            ),
          ],
          LoadMoreRow(loading: state.loadingMore, failed: state.moreFailure != null, onRetry: notifier.loadMore),
        ],
      );
    }
    return RefreshIndicator(
      onRefresh: notifier.refresh,
      child: NotificationListener<ScrollNotification>(
        onNotification: (notification) => nearEnd(notification, notifier.loadMore),
        child: SingleChildScrollView(
          physics: const AlwaysScrollableScrollPhysics(),
          padding: EdgeInsets.fromLTRB(side, Space.s2, side, Space.s8),
          child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [const OfflineBanner(), content]),
        ),
      ),
    );
  }
}
