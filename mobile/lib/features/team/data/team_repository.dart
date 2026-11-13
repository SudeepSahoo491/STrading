/// TEAM and referral calls (screen spec §7, §8.3). Reads only, except the milestone
/// claim, which carries an `Idempotency-Key` (one key per tap, reused on a retry). No
/// call records, edits or reassigns a referral: attribution happens only at sign-up
/// (D-069), and commission is created by the backend alone (D-080 item 5).
library;

import '../../../core/network/api_client.dart';
import '../../../core/network/api_paths.dart';
import '../../../core/network/idempotency.dart';
import '../../../core/network/json_fields.dart';
import '../../shared/loading.dart';
import 'team_models.dart';

class TeamRepository {
  TeamRepository(this._api);

  final ApiClient _api;

  static const int pageSize = 20;

  Future<Team> team() async => Team.fromJson((await _api.get(ApiPaths.team)).data);

  Future<PageOf<LevelAReferral, Null>> levelA(String? cursor) async {
    final json = (await _api.get(ApiPaths.referralLevelA, query: _query(cursor))).object;
    return PageOf(
      items: [for (final item in json.list('items')) LevelAReferral.fromJson(item)],
      nextCursor: json.optStr('next_cursor'),
    );
  }

  Future<PageOf<LevelBReferral, LevelBMeta>> levelB(String? cursor) async {
    final json = (await _api.get(ApiPaths.referralLevelB, query: _query(cursor))).object;
    return PageOf(
      items: [for (final item in json.list('items')) LevelBReferral.fromJson(item)],
      nextCursor: json.optStr('next_cursor'),
      meta: LevelBMeta(totalCount: json.integer('total_count')),
    );
  }

  Future<PageOf<Commission, CommissionMeta>> commissions(String? cursor) async {
    final json = (await _api.get(ApiPaths.referralCommissions, query: _query(cursor))).object;
    return PageOf(
      items: [for (final item in json.list('items')) Commission.fromJson(item)],
      nextCursor: json.optStr('next_cursor'),
      meta: CommissionMeta(label: json.optStr('label')),
    );
  }

  Future<Milestones> milestones() async => Milestones.fromJson((await _api.get(ApiPaths.referralMilestones)).data);

  /// Claims one box; the server counts, checks and credits (a capacity credit only).
  Future<MilestoneClaim> claimMilestone(String code, {required IdempotentAction action}) async {
    final response = await _api.send('POST', ApiPaths.milestoneClaim(code), action: action);
    return MilestoneClaim.fromJson(response.data);
  }

  static Map<String, String> _query(String? cursor) => {'limit': '$pageSize', 'cursor': ?cursor};
}
