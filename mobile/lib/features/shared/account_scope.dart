/// The signed-in account as the feature screens see it. Feature data is scoped to the
/// account's public ID: when the session ends or another account signs in, every
/// provider that watches [accountScopeProvider] is rebuilt empty, so nothing from one
/// account is ever shown to another.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../auth/application/session_controller.dart';
import '../auth/data/auth_models.dart';

/// The account of a session the backend confirmed, or null.
final signedInAccountProvider = Provider<Account?>((ref) {
  final state = ref.watch(sessionControllerProvider);
  return state is SignedInSession ? state.account : null;
});

/// The public ID of the signed-in account; feature data providers watch it.
final accountScopeProvider = Provider<String?>(
  (ref) => ref.watch(signedInAccountProvider.select((account) => account?.publicId)),
);

/// Whether, and why not, the account may buy (state spec §2 CAPABILITY OFF, §3). Every
/// input is the server's (`status`, `capabilities.can_buy`, `terms_required`); the app
/// only chooses the words.
enum BuyBlock { none, restricted, termsRequired, unavailable }

BuyBlock buyBlockFor(Account? account) {
  if (account == null) return BuyBlock.unavailable;
  if (account.isRestricted || !account.isActive) return BuyBlock.restricted;
  if (account.canBuy) return BuyBlock.none;
  return account.termsRequired.isNotEmpty ? BuyBlock.termsRequired : BuyBlock.unavailable;
}

abstract final class BuyBlockText {
  static const String restricted = 'Buying is paused while your account is restricted.';
  static const String termsRequired = 'Accept the buyer terms to buy.';
  static const String unavailable = "Buying isn't available for this account right now.";
  static const String ownListing = "You can't buy your own listing";

  static String? of(BuyBlock block) => switch (block) {
    BuyBlock.none => null,
    BuyBlock.restricted => restricted,
    BuyBlock.termsRequired => termsRequired,
    BuyBlock.unavailable => unavailable,
  };
}
