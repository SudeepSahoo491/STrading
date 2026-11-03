/// The promotional bonus calls (owner D-124): the status read and the claim, which carries
/// an `Idempotency-Key` (one key per tap, reused on a retry). The server alone decides the
/// amount, whether it is claimable and what the claim credits.
library;

import '../../../core/network/api_client.dart';
import '../../../core/network/api_paths.dart';
import '../../../core/network/idempotency.dart';
import 'bonus_models.dart';

class BonusRepository {
  BonusRepository(this._api);

  final ApiClient _api;

  Future<BonusStatus> status() async => BonusStatus.fromJson((await _api.get(ApiPaths.promotionBonus)).data);

  Future<BonusClaim> claim({required IdempotentAction action}) async {
    final response = await _api.send('POST', ApiPaths.promotionBonusClaim, action: action);
    return BonusClaim.fromJson(response.data);
  }
}
