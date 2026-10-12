/// Purchases, Sales and Reward history (screen spec §8.9, §8.10).
///
/// * Purchases and Sales: `GET /v1/orders?role=BUYER|SELLER`, with the server's title,
///   amount (money), date and order status pill. The order screens (payment, proof of payment,
///   the seller's active order) are a later gate, so rows do not open them; settlement
///   status, deadlines and `next_action` are not part of the order list (D-3, D-4) and
///   are never derived from the status.
/// * A completed purchase offers "Rate this product" (the review composer). The list has
///   no review-eligibility field, so the server decides when the review is posted
///   (refunded, already reviewed, own product) and its answer is shown.
/// * Reward history: `GET /v1/rewards/history`, credit rows with the server's
///   description and amount, and the promotional bonus when the server reports one.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:material_symbols_icons/symbols.dart';

import '../../../app/routes.dart';
import '../../../core/format/display_format.dart';
import '../../../design/design.dart';
import '../../home/data/home_models.dart';
import '../../home/presentation/home_page.dart' show HomeRecordRow;
import '../../shared/record_list.dart';
import '../../shared/status_display.dart';
import '../application/my_providers.dart';
import '../data/my_models.dart';
import 'my_page.dart' show BonusLine, MyText;
import 'review_sheet.dart';

class OrderHistoryPage extends ConsumerStatefulWidget {
  const OrderHistoryPage({required this.role, super.key});

  final OrderRole role;

  @override
  ConsumerState<OrderHistoryPage> createState() => _OrderHistoryPageState();
}

class _OrderHistoryPageState extends ConsumerState<OrderHistoryPage> {
  /// Orders reviewed in this visit (the server confirmed the post).
  final Set<String> _reviewed = {};

  Future<void> _review(OrderSummary order) async {
    final posted = await showReviewSheet(context, order: order);
    if (posted && mounted) {
      setState(() => _reviewed.add(order.orderId));
      showStSnackbar(context, 'Review posted');
    }
  }

  @override
  Widget build(BuildContext context) {
    final bought = widget.role == OrderRole.buyer;
    final state = ref.watch(orderHistoryProvider(widget.role));
    final notifier = ref.read(orderHistoryProvider(widget.role).notifier);
    final reducedMotion = AppMotion.reduced(context);
    return RecordPage(
      title: bought ? 'Purchases' : 'Sales',
      fallback: Routes.my,
      onRefresh: notifier.refresh,
      onNearEnd: notifier.loadMore,
      children: [
        PagedRecords<OrderSummary>(
          state: state,
          onRetry: notifier.refresh,
          onLoadMore: notifier.loadMore,
          empty: bought
              ? const StStateBlock(
                  motif: SpotMotif.seal,
                  title: 'No purchases yet — explore BUY',
                  message: 'Products you buy appear here.',
                )
              : const StStateBlock(
                  motif: SpotMotif.tag,
                  title: 'No sales yet',
                  message: 'Products you sell appear here.',
                ),
          row: (order) {
            final row = HomeRecordRow(
              icon: bought ? Symbols.shopping_bag_rounded : Symbols.sell_rounded,
              title: order.title,
              amount: order.amount.display,
              amountLabel: bought ? 'Purchase price' : 'Sale price',
              date: formatDate(order.createdAt),
              status: orderStatusPill(order.status, reducedMotion: reducedMotion),
            );
            if (!bought || order.status != 'COMPLETED' || _reviewed.contains(order.orderId)) return row;
            return Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                row,
                Padding(
                  padding: const EdgeInsets.only(left: Space.s2, bottom: Space.s2),
                  child: StButton.text(
                    label: 'Rate this product',
                    icon: Symbols.star_rounded,
                    semanticLabel: 'Rate ${order.title}',
                    onPressed: () => _review(order),
                  ),
                ),
              ],
            );
          },
        ),
      ],
    );
  }
}

PillSpec rewardTypePill(RewardEntryType type) => switch (type) {
  RewardEntryType.purchaseReward => const PillSpec(
    'Purchase Reward',
    StatusFamily.neutral,
    Symbols.shopping_bag_rounded,
  ),
  RewardEntryType.sellerEvidenceReward => const PillSpec('Sale reward', StatusFamily.neutral, Symbols.sell_rounded),
  RewardEntryType.adjustment => const PillSpec('Adjustment', StatusFamily.neutral, Symbols.tune_rounded),
  RewardEntryType.reversal => const PillSpec('Reversed', StatusFamily.neutral, Symbols.undo_rounded),
};

class RewardHistoryPage extends ConsumerWidget {
  const RewardHistoryPage({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final colors = AppColors.of(context);
    final state = ref.watch(rewardHistoryProvider);
    final notifier = ref.read(rewardHistoryProvider.notifier);
    final meta = state.meta;
    return RecordPage(
      title: 'Reward history',
      fallback: Routes.my,
      onRefresh: notifier.refresh,
      onNearEnd: notifier.loadMore,
      children: [
        NoteText(meta?.label ?? MyText.rewardsNote),
        if (meta?.bonus != null) ...[const SizedBox(height: Space.s3), BonusLine(bonus: meta!.bonus!)],
        const SizedBox(height: Space.s3),
        PagedRecords<RewardEntry>(
          state: state,
          onRetry: notifier.refresh,
          onLoadMore: notifier.loadMore,
          empty: const StStateBlock(
            motif: SpotMotif.ledger,
            title: 'No rewards yet',
            message: 'Purchase Rewards and sale rewards appear here.',
          ),
          row: (entry) => RewardEntryRow(entry: entry),
        ),
        const SizedBox(height: Space.s2),
        NoteText(
          'Promotional bonus and milestone credits raise your listing limit; they are not part of Total Reward.',
          style: AppType.caption.copyWith(color: colors.textTertiary),
        ),
      ],
    );
  }
}

/// A credit-family row: the server's description, time, type pill and the order ID when
/// there is one; the amount in neutral ink as the server formats it.
class RewardEntryRow extends StatelessWidget {
  const RewardEntryRow({required this.entry, super.key});

  final RewardEntry entry;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final pill = rewardTypePill(entry.type);
    final when = formatDateTime(entry.createdAt);
    final order = entry.orderId;
    final stack = stacksAtTextScale(context);
    final amount = Text(entry.amount.display, style: AppType.amountM.copyWith(color: colors.money), softWrap: false);
    return Semantics(
      container: true,
      label:
          '${entry.description}, ${entry.amount.display}, platform credit, $when, ${pill.label}'
          '${order == null ? '' : ', order ${spellOut(order)}'}',
      excludeSemantics: true,
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: Space.s4, vertical: Space.s3),
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            const StIconTile(credit: true),
            const SizedBox(width: Space.s3),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(entry.description, style: AppType.titleS.copyWith(color: colors.textPrimary)),
                  Text(when, style: AppType.caption.copyWith(color: colors.textTertiary)),
                  const SizedBox(height: Space.s1),
                  pill.pill(),
                  if (order != null) Text('Order $order', style: AppType.monoId.copyWith(color: colors.textSecondary)),
                  if (stack) ...[const SizedBox(height: Space.s2), amount],
                ],
              ),
            ),
            if (!stack) ...[const SizedBox(width: Space.s3), amount],
          ],
        ),
      ),
    );
  }
}
