/// Order state (Riverpod, D-090). The server's answer is the only state: the screens re-fetch
/// after every action and never assume a result (§62).
library;

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../../core/providers.dart';
import '../../owned/application/owned_providers.dart';
import '../../shared/account_scope.dart';
import '../../shared/active_order.dart';
import '../data/order_models.dart';
import '../data/order_repository.dart';

final orderRepositoryProvider = Provider<OrderRepository>((ref) => OrderRepository(ref.watch(apiClientProvider)));

final orderProvider = FutureProvider.autoDispose.family<OrderDetail, String>((ref, orderId) async {
  ref.watch(accountScopeProvider);
  final order = await ref.watch(orderRepositoryProvider).order(orderId);
  if (order.isBuyer && order.status == 'COMPLETED') {
    // D-156: the purchase is complete, so its item is fetched onto the phone by itself.
    unawaited(ref.read(ownedLibraryProvider.notifier).refresh());
  }
  return order;
}, retry: noProviderRetry);

final refundsProvider = FutureProvider.autoDispose<List<RefundCase>>((ref) {
  ref.watch(accountScopeProvider);
  return ref.watch(orderRepositoryProvider).refunds();
}, retry: noProviderRetry);

final refundProvider = FutureProvider.autoDispose.family<RefundCase, String>((ref, refundId) {
  ref.watch(accountScopeProvider);
  return ref.watch(orderRepositoryProvider).refund(refundId);
}, retry: noProviderRetry);

/// How the amount field reads a typed rupee value: whole integers only, so no float ever touches
/// money. Returns paise, or null when it is not a plain amount with up to two decimals.
int? parseRupees(String text) {
  final match = RegExp(r'^([0-9]{1,7})(?:\.([0-9]{1,2}))?$').firstMatch(text.trim().replaceAll(',', ''));
  if (match == null) return null;
  final fraction = (match.group(2) ?? '').padRight(2, '0');
  final paise = int.parse(match.group(1)!) * 100 + int.parse(fraction);
  return paise == 0 ? null : paise;
}
