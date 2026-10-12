/// The Balance Record (owner, D-084; UI_SPEC §9; screen spec §8.8): Income and Expense
/// tabs, the documented chips of each tab, and flat rows with the server's description,
/// signed amount (neutral ink, never green or red), exact IST time with seconds and,
/// only while the server shows it, "Remaining selling capacity" after that event.
///
/// A record, not a wallet: no header total, no hero number, no card around the rows.
/// The app never creates, edits, reverses or recomputes an entry; every value is the
/// server's. Private overrides never appear (the server omits them, D-084).
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:material_symbols_icons/symbols.dart';

import '../../../app/routes.dart';
import '../../../core/format/display_format.dart';
import '../../../design/design.dart';
import '../../shared/record_list.dart';
import '../application/my_providers.dart';
import '../data/my_models.dart';

class BalanceRecordPage extends ConsumerStatefulWidget {
  const BalanceRecordPage({super.key});

  @override
  ConsumerState<BalanceRecordPage> createState() => _BalanceRecordPageState();
}

class _BalanceRecordPageState extends ConsumerState<BalanceRecordPage> {
  RecordSide _side = RecordSide.income;
  RecordCategory _category = RecordCategory.all;

  RecordQuery get _query => (_side, _category);

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final state = ref.watch(balanceRecordProvider(_query));
    final notifier = ref.read(balanceRecordProvider(_query).notifier);
    final meta = state.meta;
    return RecordPage(
      title: 'Balance Record',
      fallback: Routes.my,
      onRefresh: notifier.refresh,
      onNearEnd: notifier.loadMore,
      header: [
        StSegmentedTabs(
          labels: [for (final side in RecordSide.values) side.label],
          selectedIndex: _side.index,
          onChanged: (index) => setState(() {
            _side = RecordSide.values[index];
            _category = RecordCategory.all;
          }),
        ),
        const SizedBox(height: Space.s2),
        Wrap(
          spacing: Space.s2,
          children: [
            for (final chip in _side.chips)
              StFilterChip(
                label: chip.label,
                selected: chip == _category,
                onSelected: (_) => setState(() => _category = chip),
              ),
          ],
        ),
        const SizedBox(height: Space.s3),
      ],
      children: [
        PagedRecords<BalanceRecordEvent>(
          state: state,
          grouped: false,
          onRetry: notifier.refresh,
          onLoadMore: notifier.loadMore,
          empty: const StStateBlock(
            motif: SpotMotif.ledger,
            title: 'No records yet',
            message: 'Recorded events for this filter appear here.',
          ),
          row: (event) => BalanceRecordRow(
            event: event,
            remainingLabel: meta != null && meta.remainingShown ? meta.remainingLabel : null,
          ),
        ),
        if (meta?.label != null) ...[
          const SizedBox(height: Space.s4),
          NoteText(meta!.label!, style: AppType.caption.copyWith(color: colors.textTertiary)),
        ],
      ],
    );
  }
}

/// One recorded event (88 dp three-line row): a neutral category tile (the credit glyph
/// for reward and commission rows), the description and signed amount, the time, and
/// the remaining selling capacity when [remainingLabel] is set and the event carries it.
class BalanceRecordRow extends StatelessWidget {
  const BalanceRecordRow({required this.event, required this.remainingLabel, super.key});

  final BalanceRecordEvent event;

  /// The server's label, or null while the remaining line is not shown.
  final String? remainingLabel;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final when = formatDateTimeSeconds(event.occurredAt);
    final remaining = remainingLabel == null ? null : event.remaining;
    final remainingText = remaining == null ? null : '$remainingLabel: ${remaining.display}';
    final credit = event.category == RecordCategory.reward || event.category == RecordCategory.commission;
    final icon = switch (event.category) {
      RecordCategory.buy => Symbols.shopping_bag_rounded,
      RecordCategory.sell => Symbols.sell_rounded,
      _ => Symbols.tune_rounded,
    };
    final stack = stacksAtTextScale(context);
    final amount = SignedAmount(display: event.signedAmount);
    return Semantics(
      container: true,
      label: '${event.description}, ${amount.spoken}, $when${remainingText == null ? '' : ', $remainingText'}',
      excludeSemantics: true,
      child: ConstrainedBox(
        constraints: const BoxConstraints(minHeight: 88),
        child: Padding(
          padding: const EdgeInsets.symmetric(vertical: Space.s3),
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              StIconTile(icon: icon, credit: credit),
              const SizedBox(width: Space.s3),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(event.description, style: AppType.titleS.copyWith(color: colors.textPrimary)),
                    Text(when, style: AppType.caption.copyWith(color: colors.textTertiary)),
                    if (stack) ...[const SizedBox(height: Space.s1), amount],
                    if (remainingText != null) ...[
                      const SizedBox(height: Space.s1),
                      Row(
                        children: [
                          CeilingGlyph(color: colors.textSecondary, size: 14),
                          const SizedBox(width: Space.s1),
                          Flexible(
                            child: Text(remainingText, style: AppType.amountS.copyWith(color: colors.textSecondary)),
                          ),
                        ],
                      ),
                    ],
                  ],
                ),
              ),
              if (!stack) ...[const SizedBox(width: Space.s3), amount],
            ],
          ),
        ),
      ),
    );
  }
}
