/// Commission history (screen spec §8.10; `GET /v1/referral/commission-history`), from
/// TEAM and from MY: who the commission came from, the server's amount (neutral ink on a
/// credit row), the time and the status pill (state spec §10). Paged on the server
/// cursor. Commission is platform credit, never cash.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:material_symbols_icons/symbols.dart';

import '../../../core/format/display_format.dart';
import '../../../design/design.dart';
import '../../shared/record_list.dart';
import '../../shared/status_display.dart';
import '../application/team_providers.dart';
import '../data/team_models.dart';
import 'team_page.dart';

PillSpec commissionStatusPill(CommissionStatus status) => switch (status) {
  CommissionStatus.confirmed => const PillSpec('Credited', StatusFamily.verified, Symbols.check_circle_rounded),
  CommissionStatus.pending => const PillSpec('Pending', StatusFamily.warning, Symbols.schedule_rounded),
  CommissionStatus.cancelled => const PillSpec('Cancelled', StatusFamily.neutral, Symbols.block_rounded),
  CommissionStatus.reversed => const PillSpec('Reversed', StatusFamily.neutral, Symbols.undo_rounded),
};

class CommissionHistoryPage extends ConsumerWidget {
  const CommissionHistoryPage({required this.fallback, super.key});

  /// The tab root Back returns to (TEAM or MY).
  final String fallback;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final state = ref.watch(commissionsProvider);
    final notifier = ref.read(commissionsProvider.notifier);
    final label = state.meta?.label;
    return RecordPage(
      title: 'Commission history',
      fallback: fallback,
      onRefresh: notifier.refresh,
      onNearEnd: notifier.loadMore,
      children: [
        NoteText(label ?? TeamText.commissionLabel),
        const SizedBox(height: Space.s3),
        PagedRecords<Commission>(
          state: state,
          onRetry: notifier.refresh,
          onLoadMore: notifier.loadMore,
          empty: const StStateBlock(
            motif: SpotMotif.ledger,
            title: 'No commission yet',
            message: 'Commission from your Level A purchases appears here.',
          ),
          row: (item) => CommissionRow(item: item),
        ),
      ],
    );
  }
}

class CommissionRow extends StatelessWidget {
  const CommissionRow({required this.item, super.key});

  final Commission item;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final pill = commissionStatusPill(item.status);
    final from = 'From ${item.referredUsername}';
    final when = formatDateTime(item.createdAt);
    final stack = stacksAtTextScale(context);
    final amount = Text(item.amount.display, style: AppType.amountM.copyWith(color: colors.money), softWrap: false);
    return Semantics(
      container: true,
      label: 'Referral commission, $from, ${item.amount.display}, platform credit, $when, ${pill.label}',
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
                  Text(from, style: AppType.titleS.copyWith(color: colors.textPrimary)),
                  Text(when, style: AppType.caption.copyWith(color: colors.textTertiary)),
                  const SizedBox(height: Space.s1),
                  pill.pill(),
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
