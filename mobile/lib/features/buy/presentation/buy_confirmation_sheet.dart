/// The Buy confirmation sheet (screen spec §4.5), up to the checkout boundary only.
///
/// It shows the product, the actual price (money), the Purchase Reward as platform
/// credit that stays pending until the purchase is verified, the mandatory disclaimer
/// and the licence. "Lock order" goes through the [CheckoutGate]; while checkout and
/// the payment-route decision (D-5) are pending, the gate stops there and nothing is
/// sent to the server: no route radio cards, no payment instruction and no evidence.
/// The licence terms version and the terms checkbox wait for the contract (the
/// listing detail does not return a terms version) and for D-1.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:material_symbols_icons/symbols.dart';

import '../../../design/design.dart';
import '../application/checkout_gate.dart';
import '../data/buy_models.dart';
import '../domain/product_type.dart';

Future<void> showBuyConfirmationSheet(BuildContext context, {required PublicListing listing}) =>
    showStBottomSheet<void>(
      context,
      title: 'Confirm purchase',
      builder: (_) => BuyConfirmationContent(listing: listing),
    );

class BuyConfirmationContent extends ConsumerStatefulWidget {
  const BuyConfirmationContent({required this.listing, super.key});

  final PublicListing listing;

  @override
  ConsumerState<BuyConfirmationContent> createState() => _BuyConfirmationContentState();
}

class _BuyConfirmationContentState extends ConsumerState<BuyConfirmationContent> {
  CheckoutStart? _result;

  void _lockOrder() =>
      setState(() => _result = ref.read(checkoutGateProvider).start(BuyIntent(listingId: widget.listing.listingId)));

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final listing = widget.listing;
    final stopped = _result is CheckoutNotAvailable;
    return ClayScope(
      child: Flexible(
        child: SingleChildScrollView(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Text(listing.title, style: AppType.titleM.copyWith(color: colors.textPrimary)),
              Text(
                productTypeDisplay(listing.productType).label,
                style: AppType.bodyS.copyWith(color: colors.textSecondary),
              ),
              const SizedBox(height: Space.s4),
              MoneyAmount(display: listing.price.display, size: AmountSize.l, label: 'Price'),
              const SizedBox(height: Space.s4),
              CreditAmount(
                display: listing.purchaseReward.label,
                label: 'Purchase Reward',
                pending: true,
                pendingText: 'Pending until verified',
              ),
              const SizedBox(height: Space.s1),
              Text(StRewardCard.note, style: AppType.caption.copyWith(color: colors.textTertiary)),
              const SizedBox(height: Space.s2),
              Text(listing.rewardDisclaimer, style: AppType.bodyS.copyWith(color: colors.textSecondary)),
              const SizedBox(height: Space.s3),
              Text('Licence: ${listing.licence.typeName}', style: AppType.bodyM.copyWith(color: colors.textPrimary)),
              if (stopped) ...[
                const SizedBox(height: Space.s4),
                const StBanner(
                  family: StatusFamily.info,
                  icon: Symbols.info_rounded,
                  message: CheckoutNotAvailable.message,
                ),
              ],
              const SizedBox(height: Space.s5),
              StButton(label: 'Lock order', expand: true, onPressed: stopped ? null : _lockOrder),
              const SizedBox(height: Space.s2),
              StButton.text(label: stopped ? 'Close' : 'Cancel', onPressed: () => Navigator.of(context).pop()),
            ],
          ),
        ),
      ),
    );
  }
}
