import 'package:flutter_test/flutter_test.dart';
import 'package:strading/core/format/display_format.dart';
import 'package:strading/core/network/api_failure.dart';
import 'package:strading/core/network/api_paths.dart';
import 'package:strading/features/my/data/my_models.dart';
import 'package:strading/features/team/data/team_models.dart';
import 'package:strading/features/team/presentation/team_page.dart';

import 'team_my_fakes.dart';

Matcher get _protocolFailure => throwsA(isA<ApiFailure>().having((f) => f.kind, 'kind', ApiFailureKind.protocol));

void main() {
  group('TEAM models', () {
    test('the Level A commission rate reads as a plain percentage (change request #15)', () {
      expect(TeamText.commissionRate(250), contains(' 2.5% '));
      expect(TeamText.commissionRate(125), contains(' 1.25% '));
      expect(TeamText.commissionRate(205), contains(' 2.05% '));
      expect(TeamText.commissionRate(1000), contains(' 10% '));
      expect(TeamText.commissionRate(1010), contains(' 10.1% '));
      expect(TeamText.commissionRate(250), contains('Level A referrals'));
      expect(ReferralDashboard.fromJson(dashboard()).commissionRateBps, 250);
    });

    test('the team answer parses verbatim', () {
      final t = Team.fromJson(team(link: 'https://example.test/r/ASHA7K2Q'));
      expect(t.referral.code, 'ASHA7K2Q');
      expect(t.referral.shareLink, 'https://example.test/r/ASHA7K2Q');
      expect(t.referral.status, ReferralCodeStatus.active);
      expect(t.dashboard.commissionTotal.display, '₹311.50');
      expect(t.dashboard.eligibleVolume.display, '₹62,300');
      expect(t.dashboard.label, commissionLabel);
    });

    test('an unknown status or a missing field is a protocol failure, never a guess', () {
      expect(() => ReferralCode.fromJson(referralCode(status: 'FROZEN')), _protocolFailure);
      expect(() => Commission.fromJson(commission(1, status: 'PAID')), _protocolFailure);
      expect(() => Milestone.fromJson(milestone('A', 50, '₹3,500', status: 'OPEN')), _protocolFailure);
      expect(() => ReferralDashboard.fromJson({...dashboard()}..remove('commission_reversed')), _protocolFailure);
    });

    test('a Level B row carries only the masked username, whatever else arrives', () {
      final row = LevelBReferral.fromJson({'masked_username': 'ma***a', 'amount': 'ignored', 'phone': 'ignored'});
      expect(row.maskedUsername, 'ma***a');
    });

    test('the nearest milestone is the first box the server has not marked claimed', () {
      expect(Milestones.fromJson(milestones()).nearest!.code, 'A');
      final allClaimed = milestones();
      for (final m in allClaimed['milestones']! as List<Map<String, Object?>>) {
        m['status'] = 'CLAIMED';
      }
      expect(Milestones.fromJson(allClaimed).nearest, isNull);
    });

    test('a claim answer must say CLAIMED', () {
      final claim = {
        'claim_id': 'RMC-AAAAAAAAAAAA',
        'code': 'A',
        'reward': {'amount_paise': 1, 'display': '₹3,500'},
      };
      expect(MilestoneClaim.fromJson({...claim, 'status': 'CLAIMED'}).reward.display, '₹3,500');
      expect(() => MilestoneClaim.fromJson({...claim, 'status': 'PENDING'}), _protocolFailure);
    });
  });

  group('MY models', () {
    test('rewards keep the server totals and both components', () {
      final r = RewardsOverview.fromJson(myRewardSummary());
      expect(r.today.totalReward.display, '₹147.64');
      expect(r.today.purchaseRewards.display, '₹136.99');
      expect(r.total.confirmedCommission.display, '₹311.50');
    });

    test('bonus, behaviour and record enums are strict', () {
      expect(PromotionalBonus.fromJson(bonus(state: 'LOCKED')).state, BonusState.locked);
      expect(() => PromotionalBonus.fromJson(bonus(state: 'EXPIRED')), _protocolFailure);
      expect(() => BehaviourSummary.fromJson(behaviour(restrictions: ['BANNED'])), _protocolFailure);
      expect(() => BalanceRecordEvent.fromJson(recordEvent(category: 'WALLET')), _protocolFailure);
      expect(() => RewardEntry.fromJson(rewardEntry(1, type: 'CASHBACK')), _protocolFailure);
    });

    test('help is offered only while a case is open and not yet asked about', () {
      expect(BehaviourSummary.fromJson(behaviour()).canAskForHelp, isFalse);
      final open = BehaviourSummary.fromJson(behaviour(restricted: true, cases: [openCase()]));
      expect(open.canAskForHelp, isTrue);
      expect(open.helpRequested, isFalse);
      final asked = BehaviourSummary.fromJson(behaviour(restricted: true, cases: [openCase(asked: true)]));
      expect(asked.canAskForHelp, isFalse);
      expect(asked.helpRequested, isTrue);
    });

    test('the meter reads the server points; an unreadable value hides it', () {
      expect(BehaviourSummary.fromJson(behaviour(points: '7.5')).meterPoints, 7.5);
      expect(BehaviourSummary.fromJson(behaviour(points: 'n/a')).meterPoints, isNull);
    });

    test('a record event without remaining capacity keeps it absent', () {
      expect(BalanceRecordEvent.fromJson(recordEvent(remaining: null)).remaining, isNull);
      expect(BalanceRecordEvent.fromJson(recordEvent()).signedAmount, '+₹2,129.00');
    });

    test('the chips per tab are exactly the documented ones (UI_SPEC §9)', () {
      expect(RecordSide.income.chips.map((c) => c.label), ['All', 'Buy', 'Reward', 'Commission', 'System']);
      expect(RecordSide.expense.chips.map((c) => c.label), ['All', 'Sell', 'System']);
    });
  });

  group('paths and formatting', () {
    test('path builders accept only well-formed IDs and codes', () {
      expect(ApiPaths.milestoneClaim('A'), '/v1/referral/milestones/A/claim');
      expect(() => ApiPaths.milestoneClaim('A/../x'), throwsArgumentError);
      expect(() => ApiPaths.milestoneClaim('ABCDE'), throwsArgumentError);
      expect(ApiPaths.session('SES-AAAAAAAAAAAA'), '/v1/auth/sessions/SES-AAAAAAAAAAAA');
      expect(() => ApiPaths.session('../admin'), throwsArgumentError);
      expect(ApiPaths.order('ORD-AAAAAAAAAAAA'), '/v1/orders/ORD-AAAAAAAAAAAA');
    });

    test('Balance Record time is IST with seconds', () {
      expect(formatDateTimeSeconds(DateTime.utc(2026, 10, 4, 7, 29, 50)), '4 Oct 2026, 12:59:50 pm');
      expect(formatDateTimeSeconds(DateTime.utc(2026, 10, 4, 18, 30, 5)), '5 Oct 2026, 12:00:05 am');
    });
  });
}
