import '../auth/auth_fakes.dart';
import '../marketplace/market_fakes.dart';

/// TEAM and MY response bodies shaped exactly like the consumer contract
/// (backend/openapi/api-v1.json).
const String commissionLabel = 'Referral commission (platform reward). Not cash and not withdrawable.';
const String balanceFooter =
    'Selling capacity is the most you can set when listing. It is not cash, cannot be withdrawn or transferred, '
    'and is not an investment.';

Map<String, Object?> referralCode({String status = 'ACTIVE', String? link}) => {
  'code': 'ASHA7K2Q',
  'share_link': link,
  'status': status,
};

Map<String, Object?> dashboard({int pendingPaise = 0}) => {
  'total_direct_referrals': 12,
  'active_direct_referrals': 9,
  'level_a_transactions': 31,
  'eligible_volume': money(6230000, '₹62,300'),
  'commission_earned_today': money(1065, '₹10.65'),
  'commission_earned_total': money(31150, '₹311.50'),
  'commission_pending': money(pendingPaise, pendingPaise == 0 ? '₹0.00' : '₹4.00'),
  'commission_reversed': money(1000, '₹10.00'),
  'label': commissionLabel,
};

Map<String, Object?> team({String status = 'ACTIVE', String? link, int pendingPaise = 0}) => {
  'referral': referralCode(status: status, link: link),
  'dashboard': dashboard(pendingPaise: pendingPaise),
};

Map<String, Object?> levelA(int n, {String username = 'ravi_k'}) => {
  'sequence_no': n,
  'username': username,
  'eligible_purchase_count': 3,
  'commission_earned': money(3195, '₹31.95'),
  'joined_at': '2026-10-01T06:00:00Z',
};

Map<String, Object?> levelBPage(List<String> masked, {int? total, String? next}) => {
  'items': [
    for (final m in masked) {'masked_username': m},
  ],
  'next_cursor': next,
  'total_count': total ?? masked.length,
};

Map<String, Object?> commission(int n, {String status = 'CONFIRMED'}) => {
  'commission_id': 'COM-${'$n'.padLeft(12, '0')}',
  'referred_username': 'ravi_k',
  'amount': money(1065, '₹10.65'),
  'rate_bps': 50,
  'status': status,
  'confirm_after': '2026-10-04T07:29:50Z',
  'created_at': '2026-10-04T07:29:50Z',
  'status_at': '2026-10-04T07:29:50Z',
};

Map<String, Object?> commissionPage(List<Map<String, Object?>> items, {String? next}) => {
  'items': items,
  'next_cursor': next,
  'label': commissionLabel,
};

Map<String, Object?> milestone(
  String code,
  int required,
  String reward, {
  int completed = 32,
  String status = 'LOCKED',
}) => {
  'code': code,
  'required_referrals': required,
  'completed_referrals': completed,
  'reward': money(0, reward),
  'status': status,
};

Map<String, Object?> milestones({String first = 'LOCKED', int completed = 32}) => {
  'completed_referrals': completed,
  'milestones': [
    milestone('A', 50, '₹3,500', completed: completed, status: first),
    milestone('B', 80, '₹6,000', completed: completed),
    milestone('C', 150, '₹10,000', completed: completed),
  ],
  'note':
      'Resale-capacity credit only: not cash, not withdrawable, not usable at checkout and not part of Total Reward.',
};

Map<String, Object?> myRewardSummary() {
  Map<String, Object?> totals(String purchase, String commission, String total) => {
    'purchase_rewards': money(0, purchase),
    'confirmed_referral_commission': money(0, commission),
    'total_reward': money(0, total),
  };
  return {
    'today': totals('₹136.99', '₹10.65', '₹147.64'),
    'total': totals('₹1,204.10', '₹311.50', '₹1,515.60'),
    'label':
        'Rewards are platform credits. They are not cash, cannot be withdrawn or transferred, and are not an investment.',
  };
}

Map<String, Object?> rewardEntry(int n, {String type = 'PURCHASE_REWARD', String display = '₹136.99'}) => {
  'entry_id': 'RWD-${'$n'.padLeft(12, '0')}',
  'entry_type': type,
  'description': type == 'REVERSAL' ? 'Reward reversal' : 'Purchase reward',
  'amount': money(13699, display),
  'order_id': 'ORD-AAAAAAAAAAAA',
  'created_at': '2026-10-04T07:29:50Z',
};

Map<String, Object?> bonus({String state = 'USABLE'}) => {
  'bonus_id': 'PRB-AAAAAAAAAAAA',
  'amount': money(46700, '₹467'),
  'state': state,
  'description': 'Promotional bonus. Adds to the price you can set when listing. Not cash.',
  'granted_at': '2026-10-01T06:00:00Z',
};

Map<String, Object?> rewardHistory(List<Map<String, Object?>> items, {Map<String, Object?>? bonus, String? next}) => {
  'items': items,
  'next_cursor': next,
  'promotional_bonus': bonus,
  'label':
      'Rewards are platform credits. They are not cash, cannot be withdrawn or transferred, and are not an investment.',
};

Map<String, Object?> behaviour({
  String points = '8.0',
  bool restricted = false,
  List<String> restrictions = const [],
  List<Map<String, Object?>> cases = const [],
}) => {
  'points': points,
  'points_display': '$points / 10',
  'restricted': restricted,
  'restrictions': restrictions,
  'open_cases': cases,
  'rules_text': 'Seller evidence overdue at 12 hours: −2.0. At 4.0 the account is restricted.',
  'rules_version': 1,
};

Map<String, Object?> openCase({bool asked = false}) => {
  'case_id': 'CAS-AAAAAAAAAAAA',
  'case_type': 'INTERVENTION',
  'help_requested': asked,
};

Map<String, Object?> behaviourEvent() => {
  'rule_code': 'SELLER_EVIDENCE_12H',
  'description': 'Seller evidence overdue (12 hours)',
  'change': '-2.0',
  'points_before': '10.0',
  'points_after': '8.0',
  'order_id': 'ORD-AAAAAAAAAAAA',
  'created_at': '2026-10-04T07:29:50Z',
};

Map<String, Object?> recordEvent({
  String category = 'BUY',
  String description = 'Purchased Sunset over the ghats',
  String signed = '+₹2,129.00',
  String? remaining = '₹2,129.00',
}) => {
  'event_id': 'k-1',
  'type': category == 'BUY' ? 'BUY' : 'PURCHASE_REWARD',
  'category': category,
  'description': description,
  'amount': money(212900, '₹2,129.00'),
  'signed_amount': signed,
  'occurred_at': '2026-10-04T07:29:50Z',
  'reference': 'ORD-AAAAAAAAAAAA',
  'remaining_selling_capacity': remaining == null ? null : money(212900, remaining),
};

Map<String, Object?> balanceRecord(
  String side,
  String category,
  List<Map<String, Object?>> items, {
  bool shown = true,
  String? next,
}) => {
  'side': side,
  'category': category,
  'remaining_shown': shown,
  'remaining_label': 'Remaining selling capacity',
  'items': items,
  'next_cursor': next,
  'label': balanceFooter,
};

Map<String, Object?> session({String id = 'SES-AAAAAAAAAAAA', bool current = true}) => {
  'session_id': id,
  'platform': 'ANDROID',
  'app_version': '1.0.0',
  'created_at': '2026-10-04T07:29:50Z',
  'last_seen_at': '2026-10-12T09:00:00Z',
  'current': current,
};

/// A signed-in account with TEAM and MY answering like the local stack.
void teamMy(
  FakeBackend backend, {
  Map<String, Object?>? account,
  Map<String, Object?>? teamBody,
  List<Map<String, Object?>>? levelAItems,
  Map<String, Object?>? behaviourBody,
  Map<String, Object?>? milestonesBody,
  Map<String, Object?>? rewardHistoryBody,
  List<Map<String, Object?>> bought = const [],
  List<Map<String, Object?>> sessions = const [],
}) {
  marketplace(backend, account: account, bought: bought);
  backend.reset('/v1/rewards/summary', (_) => ok(myRewardSummary()));
  backend.on('/v1/team', (_) => ok(teamBody ?? team()));
  backend.on('/v1/referral/level-a', (_) => ok(page(levelAItems ?? [levelA(1), levelA(2, username: 'meera_s')])));
  backend.on('/v1/referral/level-b', (_) => ok(levelBPage(['ma***a', 'ka***n'], total: 2)));
  backend.on('/v1/referral/commission-history', (_) => ok(commissionPage([commission(1)])));
  backend.on('/v1/referral/milestones', (_) => ok(milestonesBody ?? milestones()));
  backend.on('/v1/behaviour/summary', (_) => ok(behaviourBody ?? behaviour()));
  backend.on('/v1/behaviour/history', (_) => ok(page([behaviourEvent()])));
  backend.on('/v1/rewards/history', (_) => ok(rewardHistoryBody ?? rewardHistory([rewardEntry(1)])));
  backend.on('/v1/balance-record', (request) {
    final side = request.url.queryParameters['side']!;
    final category = request.url.queryParameters['category']!;
    return ok(balanceRecord(side, category, category == 'SYSTEM' ? [] : [recordEvent()]));
  });
  backend.on(
    '/v1/auth/sessions',
    (_) => ok({
      'sessions': sessions.isEmpty ? [session()] : sessions,
    }),
  );
}
