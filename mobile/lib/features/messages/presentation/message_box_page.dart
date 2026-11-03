/// The Message Box (UI_SPEC §11; screen spec §2.2; state spec §11; D-078), opened full
/// screen from the top-right button on every tab.
///
/// * Rows are the server's messages, newest first, cursor paged: category icon tile,
///   title (weight shows unread), two-line body, time, an unread dot with the word
///   "Unread" for assistive technology, and "Edited" for a revised alert. Alerts and
///   announcements are read-only cards.
/// * Opening a message marks it read through `POST /v1/notifications/{id}/read`; the row
///   and the badge change only after the server confirmed it. A failure leaves it unread.
/// * A message leads only to screens the app has and only through its own route table,
///   with an ID in the contract's public-ID form: a ticket opens its Customer Care thread,
///   a product or listing opens the seller's screen. Orders, refunds, reports, cases and
///   reviews have no screen yet, so those messages do not navigate.
/// * Sections (All · Orders · Reports · Support · Security) need the server's section
///   filter (C-8); it is not specified yet, so only the full list is shown and nothing is
///   filtered on the device.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:material_symbols_icons/symbols.dart';

import '../../../app/routes.dart';
import '../../../core/format/display_format.dart';
import '../../../design/design.dart';
import '../../promotions/presentation/bonus_rules.dart';
import '../../shared/record_list.dart';
import '../application/message_providers.dart';
import '../data/message_models.dart';

abstract final class MessageText {
  static const String title = 'Message Box';
  static const String emptyTitle = 'No messages';
  static const String emptyMessage =
      'Updates about your orders, rewards, reports and Customer Care replies appear here.';
  static const String unread = 'Unread';
  static const String edited = 'Edited';
  static const String ruleBook = 'Rule book';
  static const String ruleBookHint = 'Opens the bonus rule book';
}

final RegExp _ticketId = RegExp(r'^TKT-[0-9A-Za-z]{12}$');
final RegExp _productId = RegExp(r'^PRD-[0-9A-Za-z]{12}$');
final RegExp _listingId = RegExp(r'^LST-[0-9A-Za-z]{12}$');
final RegExp _orderId = RegExp(r'^ORD-[0-9A-Za-z]{12}$');
final RegExp _refundId = RegExp(r'^RFD-[0-9A-Za-z]{12}$');

/// Where a message may lead: only to an existing screen, only with an ID in its exact
/// public-ID form. Anything else (no target, a target without a screen, a malformed ID)
/// stays in the Message Box.
String? messageDestination(NotificationTarget? target) {
  if (target == null) return null;
  return switch (target.type) {
    TargetType.ticket when _ticketId.hasMatch(target.id) => Routes.mySupportTicket(target.id),
    TargetType.product when _productId.hasMatch(target.id) => Routes.sellProduct(target.id),
    TargetType.listing when _listingId.hasMatch(target.id) => Routes.sellListing(target.id),
    TargetType.order when _orderId.hasMatch(target.id) => Routes.order(target.id),
    TargetType.refund when _refundId.hasMatch(target.id) => Routes.myRefund(target.id),
    _ => null,
  };
}

/// A message that opens the bonus rule book in place (owner D-124).
bool opensBonusRules(NotificationTarget? target) => target?.type == TargetType.bonusRules;

/// Words for the destination, read after the message by assistive technology.
String? _destinationHint(NotificationTarget? target) => opensBonusRules(target)
    ? MessageText.ruleBookHint
    : messageDestination(target) == null
    ? null
    : switch (target!.type) {
        TargetType.ticket => 'Opens the Customer Care ticket',
        TargetType.product => 'Opens the product',
        TargetType.order => 'Opens the order',
        TargetType.refund => 'Opens the refund',
        _ => 'Opens the listing',
      };

IconData _categoryIcon(NotificationCategory category) => switch (category) {
  NotificationCategory.order => Symbols.shopping_bag_rounded,
  NotificationCategory.payment => Symbols.payments_rounded,
  NotificationCategory.reward => Symbols.redeem_rounded,
  NotificationCategory.behaviour => Symbols.speed_rounded,
  NotificationCategory.report => Symbols.flag_rounded,
  NotificationCategory.support => Symbols.support_agent_rounded,
  NotificationCategory.security => Symbols.shield_rounded,
  NotificationCategory.listing => Symbols.storefront_rounded,
  NotificationCategory.account => Symbols.person_rounded,
  NotificationCategory.refund => Symbols.currency_exchange_rounded,
  NotificationCategory.alert => Symbols.notification_important_rounded,
  NotificationCategory.announcement => Symbols.campaign_rounded,
};

class MessageBoxPage extends ConsumerWidget {
  const MessageBoxPage({super.key});

  Future<void> _open(BuildContext context, WidgetRef ref, InboxItem item) async {
    final destination = messageDestination(item.target);
    // Marking read runs alongside the navigation; the message stays in the list either way.
    final reading = markMessageRead(ref, item);
    if (opensBonusRules(item.target)) {
      await showBonusRules(context);
    } else if (destination != null) {
      await context.push(destination);
    }
    await reading;
  }

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final state = ref.watch(inboxProvider);
    final notifier = ref.read(inboxProvider.notifier);
    return RecordPage(
      title: MessageText.title,
      fallback: Routes.home,
      onRefresh: notifier.refresh,
      onNearEnd: notifier.loadMore,
      children: [
        PagedRecords<InboxItem>(
          state: state,
          onRetry: notifier.refresh,
          onLoadMore: notifier.loadMore,
          empty: const StStateBlock(
            motif: SpotMotif.ledger,
            title: MessageText.emptyTitle,
            message: MessageText.emptyMessage,
          ),
          row: (item) => MessageRow(item: item, onOpen: () => unawaited(_open(context, ref, item))),
        ),
      ],
    );
  }
}

class MessageRow extends StatelessWidget {
  const MessageRow({required this.item, required this.onOpen, super.key});

  final InboxItem item;
  final VoidCallback onOpen;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final time = formatDateTime(item.createdAt);
    final navigates = messageDestination(item.target) != null || opensBonusRules(item.target);
    final hint = _destinationHint(item.target);
    final card = item.kind != NotificationKind.system;
    final label = [
      if (!item.read) MessageText.unread,
      item.title,
      item.body,
      time,
      if (item.edited) MessageText.edited,
      ?hint,
    ].join('. ');
    final content = Row(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Container(
          width: 40,
          height: 40,
          decoration: BoxDecoration(
            color: item.category == NotificationCategory.reward ? colors.creditContainer : colors.surfaceInset,
            borderRadius: BorderRadius.circular(Radii.md),
          ),
          child: Icon(
            _categoryIcon(item.category),
            size: 20,
            color: item.category == NotificationCategory.reward ? colors.credit : colors.textSecondary,
          ),
        ),
        const SizedBox(width: Space.s3),
        Expanded(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(
                item.title,
                style: AppType.titleS.copyWith(
                  color: colors.textPrimary,
                  fontWeight: item.read ? FontWeight.w500 : FontWeight.w600,
                ),
              ),
              const SizedBox(height: Space.s1),
              Text(
                item.body,
                maxLines: card ? null : 2,
                overflow: card ? null : TextOverflow.ellipsis,
                style: AppType.bodyS.copyWith(color: colors.textSecondary),
              ),
              if (opensBonusRules(item.target)) ...[const SizedBox(height: Space.s2), const _RuleBookLink()],
              const SizedBox(height: Space.s1),
              Text(
                item.edited ? '$time · ${MessageText.edited}' : time,
                style: AppType.caption.copyWith(color: colors.textTertiary),
              ),
            ],
          ),
        ),
        const SizedBox(width: Space.s2),
        Column(
          children: [
            if (!item.read)
              Container(
                key: const ValueKey('unread-dot'),
                width: 8,
                height: 8,
                margin: const EdgeInsets.only(top: Space.s1),
                decoration: BoxDecoration(color: colors.primary, shape: BoxShape.circle),
              ),
            if (navigates) const Icon(Symbols.chevron_right_rounded),
          ],
        ),
      ],
    );
    return Semantics(
      container: true,
      button: true,
      label: label,
      excludeSemantics: true,
      onTap: onOpen,
      child: InkWell(
        onTap: onOpen,
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: Space.s4, vertical: Space.s3),
          child: card
              ? Container(
                  padding: const EdgeInsets.all(Space.s3),
                  decoration: BoxDecoration(
                    color: item.kind == NotificationKind.announcement ? colors.primaryContainer : colors.surfaceInset,
                    borderRadius: BorderRadius.circular(Radii.md),
                  ),
                  child: content,
                )
              : content,
        ),
      ),
    );
  }
}

/// The visible "Rule book" link with its dot on the bonus message (owner D-124). The whole
/// row opens the rule book; this marks where.
class _RuleBookLink extends StatelessWidget {
  const _RuleBookLink();

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: Space.s3, vertical: Space.s1),
      decoration: BoxDecoration(color: colors.primaryContainer, borderRadius: Radii.pill),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          Container(
            width: 8,
            height: 8,
            decoration: BoxDecoration(color: colors.primary, shape: BoxShape.circle),
          ),
          const SizedBox(width: Space.s2),
          Icon(Symbols.menu_book_rounded, size: Sizes.iconXs, color: colors.primary),
          const SizedBox(width: Space.s1),
          Text(MessageText.ruleBook, style: AppType.labelM.copyWith(color: colors.primary)),
        ],
      ),
    );
  }
}
