import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:strading_super_admin/features/catalog.dart';

/// The sign-in, session and recovery routes the app calls from its own code.
const Set<String> _handledInCode = {
  'GET /v1/admin/auth/config',
  'POST /v1/admin/auth/login',
  'POST /v1/admin/auth/flow/phone',
  'POST /v1/admin/auth/flow/google',
  'POST /v1/admin/auth/flow/authenticator',
  'POST /v1/admin/auth/flow/authenticator-code',
  'POST /v1/admin/auth/android/login/complete',
  'POST /v1/admin/auth/android/refresh',
  'POST /v1/admin/auth/step-up',
  'POST /v1/admin/auth/action-password',
  'POST /v1/admin/auth/logout',
  'POST /v1/admin/recovery',
  'POST /v1/admin/recovery/request',
  'POST /v1/admin/recovery/{recovery_id}/complete',
  'GET /v1/admin/payment-evidence/{evidence_id}/file',
  'GET /v1/admin/attachments/{attachment_id}/file',
  // D-155: the Tutorial page (lib/features/tutorials_page.dart).
  'GET /v1/admin/tutorials',
  'POST /v1/admin/tutorials/{slot}/uploads',
  'POST /v1/admin/tutorials/{slot}',
  'POST /v1/admin/tutorials/{slot}/remove-video',
  'POST /v1/admin/tutorials/{slot}/remove',
};

/// Owner D-105 item 4: first-time setup and invitation acceptance stay on the admin web. The web
/// session completion is a browser route.
const Set<String> _webOnly = {
  'POST /v1/admin/bootstrap',
  'POST /v1/admin/bootstrap/complete',
  'POST /v1/admin/invitations/accept',
  'POST /v1/admin/invitations/accept/complete',
  'POST /v1/admin/auth/login/complete',
};

String _template(String path) => path.split('?').first;

Set<String> _catalogued() => {
  for (final screen in screens) ...[
    for (final object in screen.objects) 'GET ${_template(object.path)}',
    for (final list in screen.lists) 'GET ${_template(list.path)}',
    for (final action in screen.actions) '${action.method} ${_template(action.path)}',
  ],
};

Set<String> _contract() {
  final spec =
      jsonDecode(File('../backend/openapi/admin-api-v1.json').readAsStringSync())
          as Map<String, dynamic>;
  final paths = spec['paths'] as Map<String, dynamic>;
  return {
    for (final entry in paths.entries)
      if (entry.key.startsWith('/v1/admin'))
        for (final method in (entry.value as Map<String, dynamic>).keys)
          '${method.toUpperCase()} ${entry.key}',
  };
}

void main() {
  test('every Admin API operation has a place in the app', () {
    final missing = _contract()
        .difference(_catalogued())
        .difference(_handledInCode)
        .difference(_webOnly);
    expect(missing, isEmpty);
  });

  test('the app calls no operation the contract does not have', () {
    final unknown = _catalogued().difference(_contract());
    expect(unknown, isEmpty);
  });

  test('bootstrap and invitation acceptance are not in the app (D-105 item 4)', () {
    final source = Directory('lib')
        .listSync(recursive: true)
        .whereType<File>()
        .where((file) => file.path.endsWith('.dart'))
        .map((file) => file.readAsStringSync())
        .join();
    expect(source, isNot(contains('/v1/admin/bootstrap')));
    expect(source, isNot(contains('invitations/accept')));
  });

  test('screen links resolve', () {
    for (final screen in screens) {
      for (final list in screen.lists) {
        final target = list.openScreen;
        if (target != null) expect(screenById(target).id, target);
      }
    }
  });

  test('sensitive decisions ask for a reason', () {
    for (final id in ['case', 'order', 'refund', 'overrides', 'capacity']) {
      final actions = screenById(id).actions.where((a) => a.fields.isNotEmpty);
      for (final action in actions) {
        final reasoned = action.fields.any((f) => f.name == 'reason' || f.name == 'note');
        expect(reasoned, isTrue, reason: action.label);
      }
    }
  });

  test('a high-risk action states its effect before it runs', () {
    const covered = {
      '/freezes',
      '/adjustments',
      '/private-overrides',
      '/reward-policy',
      '/refund-obligations/settle',
      '/penalties/settlements',
    };
    final actions = screens.expand((screen) => screen.actions);
    for (final ending in covered) {
      final action = actions.firstWhere((a) => a.path.endsWith(ending) && a.method == 'POST');
      if (ending != '/adjustments') expect(action.confirm, isNotNull, reason: ending);
    }
    for (final action in actions.where((a) => a.path.contains('/refunds/{refund_id}/'))) {
      final releasesOnly = action.path.endsWith('/verify-evidence');
      if (!releasesOnly) expect(action.confirm, isNotNull, reason: action.path);
    }
  });

  test('forms take no raw JSON', () {
    expect(FieldKind.values.map((kind) => kind.name), isNot(contains('json')));
    final form = File('lib/features/generic_pages.dart').readAsStringSync();
    expect(form, isNot(contains('jsonDecode')));
    expect(form, isNot(contains('JsonEncoder')));
  });

  group('the screens match the contract', () {
    final spec =
        jsonDecode(File('../backend/openapi/admin-api-v1.json').readAsStringSync())
            as Map<String, dynamic>;
    final schemas = (spec['components'] as Map)['schemas'] as Map<String, dynamic>;

    Map<String, dynamic> resolve(Map<String, dynamic> schema) {
      final ref = schema[r'$ref'] as String?;
      return ref == null ? schema : schemas[ref.split('/').last] as Map<String, dynamic>;
    }

    Map<String, dynamic> operation(String path) =>
        ((spec['paths'] as Map)[_template(path)] as Map)['get'] as Map<String, dynamic>;

    Map<String, dynamic> dataOf(String path) {
      final ok = ((operation(path)['responses'] as Map)['200'] as Map)['content'] as Map;
      final schema = (ok['application/json'] as Map)['schema'] as Map<String, dynamic>;
      final envelope = resolve(schema)['properties'] as Map<String, dynamic>;
      return resolve(envelope['data'] as Map<String, dynamic>);
    }

    test('every column is a field the server returns', () {
      for (final screen in screens) {
        for (final list in screen.lists) {
          final data = dataOf(list.path)['properties'] as Map<String, dynamic>;
          final items = (data['items'] as Map)['items'] as Map<String, dynamic>;
          final fields = (resolve(items)['properties'] as Map<String, dynamic>).keys;
          for (final column in list.columns) {
            expect(fields, contains(column), reason: '${list.path} $column');
          }
        }
      }
    });

    test('every filter is a parameter the server accepts', () {
      for (final screen in screens) {
        for (final list in screen.lists) {
          final accepted = {
            for (final parameter in operation(list.path)['parameters'] as List<dynamic>? ?? [])
              (parameter as Map)['name'],
          };
          for (final filter in list.filters) {
            expect(accepted, contains(filter.name), reason: '${list.path} ${filter.name}');
          }
        }
      }
    });

    test('every field a form sends is one the server accepts', () {
      final paths = spec['paths'] as Map<String, dynamic>;
      for (final screen in screens) {
        for (final action in screen.actions) {
          final operations = paths[_template(action.path)] as Map<String, dynamic>;
          final operation = operations[action.method.toLowerCase()] as Map<String, dynamic>;
          final body = operation['requestBody'] as Map<String, dynamic>?;
          if (body == null) {
            expect(action.fields, isEmpty, reason: action.path);
            continue;
          }
          final json = ((body['content'] as Map)['application/json'] as Map)['schema'];
          final fields = (resolve(json as Map<String, dynamic>)['properties'] as Map).keys;
          for (final field in action.fields) {
            expect(fields, contains(field.name), reason: '${action.path} ${field.name}');
          }
        }
      }
    });

    test('records have the fields their pages read', () {
      final order = dataOf('/v1/admin/orders/{order_id}')['properties'] as Map<String, dynamic>;
      for (final key in ['evidence', 'verifications', 'review_cases', 'history', 'settlement']) {
        expect(order, contains(key));
      }
      final user = dataOf('/v1/admin/users/{user_id}')['properties'] as Map<String, dynamic>;
      for (final key in ['capacity', 'restrictions', 'milestones', 'phone_last4']) {
        expect(user, contains(key));
      }
      final capacity =
          dataOf('/v1/admin/private-overrides/users/{user_id}/capacity')['properties']
              as Map<String, dynamic>;
      for (final key in ['effective_total', 'recorded_total', 'private_overrides_total']) {
        expect(capacity, contains(key));
      }
    });
  });

  test('licences and private overrides are not sidebar destinations', () {
    expect(screenById('licences').group, isNull);
    expect(screenById('overrides').group, isNull);
  });

  test('only an original obligation or penalty offers Reverse', () {
    final refund = screenById('refunds').actions.firstWhere((a) => a.path.endsWith('/reverse'));
    expect(refund.appliesTo({'entry_type': 'REFUND_OBLIGATION'}), isTrue);
    expect(refund.appliesTo({'entry_type': 'SETTLEMENT'}), isFalse);
    final penalty = screenById('penalties').actions.firstWhere((a) => a.path.endsWith('/reverse'));
    expect(penalty.appliesTo({'entry_type': 'FALSE_UTR_PENALTY'}), isTrue);
    expect(penalty.appliesTo({'entry_type': 'SETTLEMENT'}), isFalse);
  });

  test('an open invitation can be revoked', () {
    final revoke = screenById('staff').actions.firstWhere((a) => a.path.endsWith('/revoke'));
    expect(revoke.appliesTo({'status': 'OPEN'}), isTrue);
    expect(revoke.appliesTo({'status': 'REVOKED'}), isFalse);
  });

  test('status filters offer only values the server uses', () {
    final cases = screenById('verification').lists.first.filters.single;
    expect(cases.options, contains('RESOLVED_VERIFIED'));
    expect(cases.options, isNot(contains('APPROVED')));
  });

  test('password and sign-out-everywhere end the session here too (D-105 item 7)', () {
    final actions = screenById('account').actions;
    expect(actions.firstWhere((a) => a.path.endsWith('/password')).endsSession, isTrue);
    expect(actions.firstWhere((a) => a.path.endsWith('/revoke-all')).endsSession, isTrue);
  });
}
