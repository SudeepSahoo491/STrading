import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:strading_super_admin/core/session.dart';
import 'package:strading_super_admin/design/theme.dart';
import 'package:strading_super_admin/design/widgets.dart';
import 'package:strading_super_admin/features/app.dart';
import 'package:strading_super_admin/features/catalog.dart';
import 'package:strading_super_admin/features/control_pages.dart';
import 'package:strading_super_admin/features/generic_pages.dart';
import 'package:strading_super_admin/features/record_pages.dart';
import 'package:strading_super_admin/features/shell.dart';
import 'package:strading_super_admin/features/user_pages.dart';

import 'support/fakes.dart';

const Size wide = Size(1400, 2000);
const Size tablet = Size(900, 1400);
const Size phone = Size(400, 1400);

Map<String, dynamic> money(int paise, String display) => {
  'amount_paise': paise,
  'display': display,
};

final Map<String, dynamic> _config = {
  'feature_flags': [
    {'key': 'FEATURE_FLAG_POOLED_RESALE_CAPACITY', 'value': false, 'version': 3},
  ],
  'remote_config': [
    {
      'config_class': 'ECONOMIC',
      'key': 'resale_capacity.model',
      'value': 'ITEM_BOUND',
      'version': 1,
    },
  ],
  'policies': [
    {'policy_key': 'rewards.config', 'version': 2, 'effective_from': '2026-10-01T00:00:00Z'},
    {'policy_key': 'marketplace.fee', 'version': 1, 'effective_from': '2026-10-01T00:00:00Z'},
  ],
  'editable_policies': ['rewards.config (POST /v1/admin/reward-policy)'],
  'fixed_policies': ['referrals.commission', 'marketplace.fee'],
};

final Map<String, dynamic> _rewardPolicy = {
  'current_version': 1,
  'fixed_policies': {'commission_bps': 50},
  'note': 'The commission is fixed.',
  'versions': [
    {
      'version': 1,
      'params': {'purchase_rate_bps': 620, 'purchase_fixed_paise': 500},
      'effective_from': '2026-10-01T00:00:00Z',
      'approved_by': 'STF-1',
      'reason': 'Launch',
      'created_at': '2026-10-01T00:00:00Z',
    },
  ],
};

final Map<String, dynamic> _user = {
  'user_id': 'USR-AAAAAAAAAAAA',
  'username': 'asha_reads',
  'status': 'ACTIVE',
  'phone_last4': '4321',
  'created_at': '2026-10-01T00:00:00Z',
  'behaviour_points': '9.5 / 10',
  'capacity': {
    'model': 'POOLED',
    'note': 'Recorded events only.',
    'recorded_total': money(215400, '₹2,154.00'),
  },
  'purchase_rewards_total': money(12900, '₹129.00'),
  'commission_total': money(2000, '₹20.00'),
  'direct_referrals': 2,
  'licences': 1,
  'milestones': <Object>[],
  'open_tickets': 0,
  'orders_as_buyer': 1,
  'orders_as_seller': 0,
  'outstanding_penalty': money(0, '₹0.00'),
  'owned_items': 1,
  'phone_blocked': false,
  'referrer_user_id': null,
  'refund_obligation': money(0, '₹0.00'),
  'restrictions': <Object>[],
};

/// The server for these tests: known routes, then an empty page.
Handler api([Map<String, Object?> routes = const {}]) => (request) async {
  final path = request.url.path;
  if (routes.containsKey(path)) return envelope(routes[path]);
  return envelope(switch (path) {
    '/v1/admin/config' => _config,
    '/v1/admin/reward-policy' => _rewardPolicy,
    '/v1/admin/dashboard' => {'payment_reviews_open': 3, 'tickets_open': 0},
    '/v1/admin/system-health' => {'ready': true, 'outbox_pending': 0, 'outbox_failing': 0},
    '/v1/admin/auth/session' => {'step_up_valid_until': null},
    '/v1/admin/notification-templates' => {'alerts': <Object>[], 'broadcasts': <Object>[]},
    _ => {'items': <Object>[]},
  });
};

Future<SessionManager> signedIn(Handler handler) async {
  final session = SessionManager(transportWith(handler), FakeSecurity());
  await session.adopt(SessionTokens.fromServer(tokenBody()));
  return session;
}

Future<void> pumpPage(WidgetTester tester, Widget page, {Size size = wide}) async {
  await tester.binding.setSurfaceSize(size);
  addTearDown(() => tester.binding.setSurfaceSize(null));
  await tester.pumpWidget(MaterialApp(theme: adminTheme(), home: page));
  await tester.pumpAndSettle();
}

Future<void> pumpShell(WidgetTester tester, Handler handler, {Size size = wide}) async {
  final session = await signedIn(handler);
  await pumpPage(tester, AdminShell(services: AppServices(session)), size: size);
}

void main() {
  group('navigation', () {
    testWidgets('the hierarchy is exactly the approved one', (tester) async {
      expect(navigationGroups.map((k, v) => MapEntry(k, [for (final s in v) s.title])), {
        'Overview': ['Dashboard', 'System health'],
        'Money & Reviews': ['Payment Reviews', 'Orders', 'Freezes & Blocks', 'Refunds & Disputes'],
        'People & Conduct': ['Users', 'Behaviour', 'False UTR & Penalties', 'Referrals'],
        'Content': ['Moderation', 'Product Reports', 'Reviews', 'Fraud & Risk'],
        'Customer Care': ['Customer Care', 'Message Box'],
        'Control': [
          'Record an Adjustment',
          'Rewards',
          'Staff',
          'Audit Log',
          'Configuration',
          'Tutorial',
        ],
        'Account': ['My Account & Security'],
      });
    });

    testWidgets('the sidebar opens every workspace at its own title', (tester) async {
      await pumpShell(tester, api());
      for (final screen in navigationGroups.values.expand((group) => group)) {
        await tester.tap(find.text(screen.title).first);
        await tester.pumpAndSettle();
        // Once in the sidebar and once as the page title.
        expect(find.text(screen.title), findsAtLeast(2), reason: screen.title);
        expect(tester.takeException(), isNull, reason: screen.title);
      }
    });

    testWidgets('the sidebar collapses to tooltips and expands again', (tester) async {
      await pumpShell(tester, api());
      expect(find.text('STrading Super Admin'), findsOneWidget);
      await tester.tap(find.byTooltip('Collapse navigation'));
      await tester.pumpAndSettle();
      expect(find.text('STrading Super Admin'), findsNothing);
      expect(find.byTooltip('Payment Reviews'), findsOneWidget);
      await tester.tap(find.byTooltip('Expand navigation'));
      await tester.pumpAndSettle();
      expect(find.text('Payment Reviews'), findsOneWidget);
    });

    testWidgets('a tablet shows the compact rail', (tester) async {
      await pumpShell(tester, api(), size: tablet);
      expect(find.byTooltip('Payment Reviews'), findsOneWidget);
      expect(find.byTooltip('Collapse navigation'), findsNothing);
    });

    testWidgets('the phone drawer opens, navigates and closes', (tester) async {
      await pumpShell(tester, api(), size: phone);
      expect(find.text('Payment Reviews'), findsNothing);
      await tester.tap(find.byTooltip('Open navigation'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Payment Reviews'));
      await tester.pumpAndSettle();
      expect(find.byType(Drawer), findsNothing);
      // The app bar title and the page title.
      expect(find.text('Payment Reviews'), findsNWidgets(2));
    });

    testWidgets('the active item is marked for assistive technology', (tester) async {
      await pumpShell(tester, api());
      await tester.tap(find.text('Orders').first);
      await tester.pumpAndSettle();
      Semantics item(String label) => tester.widget<Semantics>(
        find.byWidgetPredicate((w) => w is Semantics && w.properties.label == label),
      );
      expect(item('Orders').properties.selected, isTrue);
      expect(item('Dashboard').properties.selected, isFalse);
    });

    testWidgets('a sidebar item can be activated by a screen reader', (tester) async {
      await pumpShell(tester, api());
      final item = tester.widget<Semantics>(
        find.byWidgetPredicate((w) => w is Semantics && w.properties.label == 'Log out'),
      );
      expect(item.properties.onTap, isNotNull);
    });

    testWidgets('a dashboard card opens its workspace with the filter applied', (tester) async {
      final seen = <String>[];
      final inner = api();
      await pumpShell(tester, (request) {
        seen.add('${request.url.path}?${request.url.query}');
        return inner(request);
      });
      await tester.tap(find.text('Products awaiting moderation'));
      await tester.pumpAndSettle();
      expect(seen, contains('/v1/admin/products?moderation_status=PENDING'));
    });

    testWidgets('a count that spans several statuses opens the whole queue', (tester) async {
      final seen = <String>[];
      final inner = api();
      await pumpShell(tester, (request) {
        seen.add('${request.url.path}?${request.url.query}');
        return inner(request);
      });
      await tester.tap(find.text('Open payment reviews'));
      await tester.pumpAndSettle();
      expect(seen, contains('/v1/admin/verification?'));
    });

    testWidgets('back closes the drawer, then returns to Dashboard', (tester) async {
      await pumpShell(tester, api(), size: phone);
      await tester.tap(find.byTooltip('Open navigation'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Orders'));
      await tester.pumpAndSettle();
      await tester.tap(find.byTooltip('Open navigation'));
      await tester.pumpAndSettle();
      expect(find.byType(Drawer), findsOneWidget);
      await tester.binding.handlePopRoute();
      await tester.pumpAndSettle();
      expect(find.byType(Drawer), findsNothing);
      expect(find.text('Orders'), findsWidgets);
      await tester.binding.handlePopRoute();
      await tester.pumpAndSettle();
      expect(find.text('What needs you now.'), findsOneWidget);
    });

    testWidgets('back from a record returns to the list with its search kept', (tester) async {
      final seen = <String>[];
      final inner = api({
        '/v1/admin/users': {
          'items': [_user],
        },
        '/v1/admin/users/USR-AAAAAAAAAAAA': _user,
      });
      await pumpShell(tester, (request) {
        seen.add(request.url.query);
        return inner(request);
      });
      await tester.tap(find.text('Users').first);
      await tester.pumpAndSettle();
      await tester.enterText(find.byType(TextField).first, 'asha');
      await tester.testTextInput.receiveAction(TextInputAction.search);
      await tester.pumpAndSettle();
      expect(seen.last, contains('q=asha'));
      await tester.tap(find.text('USR-AAAAAAAAAAAA'));
      await tester.pumpAndSettle();
      expect(find.text('asha_reads'), findsOneWidget);
      await tester.tap(find.text('Back'));
      await tester.pumpAndSettle();
      expect(find.widgetWithText(TextField, 'asha'), findsOneWidget);
      expect(find.text('USR-AAAAAAAAAAAA'), findsOneWidget);
    });
  });

  group('sign-in lands on Dashboard', () {
    testWidgets('a resumed session opens Dashboard', (tester) async {
      final security = FakeSecurity();
      security.sealed['session.current'] = SessionTokens.fromServer(tokenBody()).toSealed();
      final transport = transportWith((request) async {
        if (request.url.path.endsWith('/android/refresh')) {
          return envelope(tokenBody(generation: 2));
        }
        return api()(request);
      });
      await tester.binding.setSurfaceSize(wide);
      addTearDown(() => tester.binding.setSurfaceSize(null));
      await tester.pumpWidget(
        SuperAdminApp(
          transport: transport,
          security: security,
          identity: FakeIdentity(),
          session: SessionManager(transport, security),
        ),
      );
      await tester.pumpAndSettle();
      expect(find.text('What needs you now.'), findsOneWidget);
      expect(find.text('Open payment reviews'), findsOneWidget);
    });

    testWidgets('an unreachable server is not a sign-out, and retry resumes', (tester) async {
      final security = FakeSecurity();
      security.sealed['session.current'] = SessionTokens.fromServer(tokenBody()).toSealed();
      var online = false;
      final transport = transportWith((request) async {
        if (!online) throw http.ClientException('offline');
        if (request.url.path.endsWith('/android/refresh')) {
          return envelope(tokenBody(generation: 2));
        }
        return api()(request);
      });
      await tester.binding.setSurfaceSize(wide);
      addTearDown(() => tester.binding.setSurfaceSize(null));
      await tester.pumpWidget(
        SuperAdminApp(
          transport: transport,
          security: security,
          identity: FakeIdentity(),
          session: SessionManager(transport, security),
        ),
      );
      await tester.pumpAndSettle();
      expect(find.textContaining('cannot be reached'), findsOneWidget);
      expect(find.text('Super Admin sign-in'), findsNothing);
      expect(security.sealed, isNotEmpty);
      online = true;
      await tester.tap(find.text('Try again'));
      await tester.pumpAndSettle();
      expect(find.text('What needs you now.'), findsOneWidget);
    });
  });

  group('step-up', () {
    testWidgets('a read never opens a dialog by itself or shows data', (tester) async {
      var asked = 0;
      final session = await signedIn((_) async => failure('STAFF_STEP_UP_REQUIRED', 403));
      session.onStepUp = () async {
        asked += 1;
        return false;
      };
      await pumpPage(tester, AuditPage(services: AppServices(session)));
      expect(asked, 0);
      expect(find.text('Verify'), findsWidgets);
      await tester.tap(find.text('Verify').first);
      await tester.pumpAndSettle();
      expect(asked, 1);
    });

    testWidgets('after verifying, the read is sent again', (tester) async {
      var verified = false;
      final session = await signedIn((request) async {
        if (!verified) return failure('STAFF_STEP_UP_REQUIRED', 403);
        return envelope({
          'items': [
            {'action': 'user.freeze', 'actor_type': 'STAFF', 'created_at': '2026-10-01T00:00:00Z'},
          ],
        });
      });
      session.onStepUp = () async => verified = true;
      await pumpPage(tester, ScreenPage(spec: screenById('audit'), services: AppServices(session)));
      await tester.tap(find.text('Verify').last);
      await tester.pumpAndSettle();
      expect(find.text('user.freeze'), findsOneWidget);
    });

    testWidgets('the action password is set first, then sent with the code (D-121)', (
      tester,
    ) async {
      final sent = <Map<String, dynamic>>[];
      var set = false;
      final session = await signedIn((request) async {
        final body = request.body.isEmpty
            ? <String, dynamic>{}
            : jsonDecode(request.body) as Map<String, dynamic>;
        if (request.url.path.endsWith('/auth/action-password')) {
          sent.add(body);
          set = true;
          return envelope({'action_password_set': true});
        }
        if (request.url.path.endsWith('/auth/step-up')) {
          sent.add(body);
          if (!set) return failure('ACTION_PASSWORD_REQUIRED', 409);
          return envelope({'step_up_valid_until': '2026-11-03T00:05:00Z'});
        }
        return envelope(<String, dynamic>{});
      });
      bool? result;
      await pumpPage(
        tester,
        Builder(
          builder: (context) => TextButton(
            onPressed: () async => result = await showDialog<bool>(
              context: context,
              builder: (_) => StepUpDialog(session: session),
            ),
            child: const Text('Open'),
          ),
        ),
      );
      await tester.tap(find.text('Open'));
      await tester.pumpAndSettle();
      expect(find.text('Action password'), findsOneWidget);
      expect(find.text('6-digit code from your authenticator app'), findsOneWidget);
      await tester.enterText(find.widgetWithText(TextField, 'Action password'), 'not-set-yet-pass');
      await tester.enterText(
        find.widgetWithText(TextField, '6-digit code from your authenticator app'),
        '123456',
      );
      await tester.tap(find.text('Verify'));
      await tester.pumpAndSettle();
      expect(find.text('Set your action password'), findsOneWidget);
      await tester.enterText(find.widgetWithText(TextField, 'Sign-in password'), 'sign-in-pass');
      await tester.enterText(
        find.widgetWithText(TextField, 'New action password'),
        'Action-Pass-1234',
      );
      await tester.enterText(
        find.widgetWithText(TextField, 'New action password again'),
        'Action-Pass-1234',
      );
      await tester.enterText(
        find.widgetWithText(TextField, '6-digit code from your authenticator app'),
        '234567',
      );
      await tester.tap(find.text('Save'));
      await tester.pumpAndSettle();
      expect(sent[1], {
        'password': 'sign-in-pass',
        'totp_code': '234567',
        'action_password': 'Action-Pass-1234',
      });
      await tester.enterText(find.widgetWithText(TextField, 'Action password'), 'Action-Pass-1234');
      await tester.enterText(
        find.widgetWithText(TextField, '6-digit code from your authenticator app'),
        '345678',
      );
      await tester.tap(find.text('Verify'));
      await tester.pumpAndSettle();
      expect(sent.last, {'action_password': 'Action-Pass-1234', 'totp_code': '345678'});
      expect(sent.last.containsKey('password'), isFalse);
      expect(result, isTrue);
    });

    testWidgets('chain integrity is its own check with its own result', (tester) async {
      var chainCalls = 0;
      final inner = api({
        '/v1/admin/audit/verify': {
          'ok': false,
          'rows_checked': 12,
          'first_bad_position': 7,
          'problem': 'Hash mismatch',
        },
      });
      final session = await signedIn((request) {
        if (request.url.path.endsWith('/audit/verify')) chainCalls += 1;
        return inner(request);
      });
      await pumpPage(tester, AuditPage(services: AppServices(session)));
      expect(chainCalls, 0);
      await tester.tap(find.text('Check chain integrity'));
      await tester.pumpAndSettle();
      expect(chainCalls, 1);
      expect(find.text('Problem found'), findsOneWidget);
      expect(find.text('First bad entry: 7'), findsOneWidget);
      expect(find.text('Not verified'), findsOneWidget);
    });
  });

  group('balance change', () {
    final capacity = {
      'user_id': 'USR-AAAAAAAAAAAA',
      'model': 'POOLED',
      'effective_total': money(215400, '₹2,154.00'),
      'recorded_total': money(215400, '₹2,154.00'),
      'private_overrides_total': money(0, '₹0.00'),
    };

    Future<List<http.Request>> open(WidgetTester tester, Handler onPost) async {
      final posts = <http.Request>[];
      final session = await signedIn((request) async {
        if (request.method == 'POST') {
          posts.add(request);
          return onPost(request);
        }
        return envelope(capacity);
      });
      await pumpPage(
        tester,
        CapacityPage(
          userId: 'USR-AAAAAAAAAAAA',
          username: 'asha_reads',
          services: AppServices(session),
        ),
      );
      return posts;
    }

    Future<void> fill(WidgetTester tester) async {
      await tester.enterText(find.widgetWithText(TextField, 'Amount (₹)'), '100.50');
      await tester.enterText(find.widgetWithText(TextField, 'Reason'), 'Owner decision.');
      await tester.pumpAndSettle();
    }

    testWidgets('the profile value opens it without looking editable', (tester) async {
      final session = await signedIn(api({'/v1/admin/users/USR-AAAAAAAAAAAA': _user}));
      await pumpPage(tester, UserPage(userId: 'USR-AAAAAAAAAAAA', services: AppServices(session)));
      final value = tester.widget<Text>(find.text('₹2,154.00'));
      expect(value.style?.decoration, isNot(TextDecoration.underline));
      expect(find.byIcon(Icons.edit), findsNothing);
    });

    testWidgets('nothing is sent until it is confirmed, and the reason is required', (
      tester,
    ) async {
      final posts = await open(tester, (_) async => envelope(<String, dynamic>{}));
      await tester.enterText(find.widgetWithText(TextField, 'Amount (₹)'), '100.50');
      await tester.tap(find.text('Review change'));
      await tester.pumpAndSettle();
      expect(find.text('Enter a reason.'), findsOneWidget);
      await tester.enterText(find.widgetWithText(TextField, 'Reason'), 'Owner decision.');
      await tester.tap(find.text('Review change'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Back').last);
      await tester.pumpAndSettle();
      expect(posts, isEmpty);
    });

    testWidgets('the private route gets a signed delta and the server result shows', (
      tester,
    ) async {
      final posts = await open(
        tester,
        (_) async => envelope({
          'override_id': 'OVR-1',
          'previous_total': money(215400, '₹2,154.00'),
          'new_total': money(205350, '₹2,053.50'),
          'replayed': false,
        }, status: 201),
      );
      await tester.tap(find.text('Decrease'));
      await tester.pumpAndSettle();
      await fill(tester);
      expect(find.textContaining('Proposed result: ₹2,053.50'), findsOneWidget);
      await tester.tap(find.text('Review change'));
      await tester.pumpAndSettle();
      expect(find.textContaining('Change: -₹100.50'), findsOneWidget);
      await tester.tap(find.text('Apply change'));
      await tester.pumpAndSettle();
      expect(posts.single.url.path, '/v1/admin/private-overrides');
      final body = jsonDecode(posts.single.body) as Map<String, dynamic>;
      expect(body['amount_paise'], -10050);
      expect(body.keys.toSet(), {'user_id', 'amount_paise', 'reason'});
      expect(posts.single.headers['Idempotency-Key'], isNotEmpty);
      expect(find.text('Confirmed by the server'), findsOneWidget);
      expect(find.text('₹2,053.50'), findsOneWidget);
    });

    testWidgets('a refusal shows no success and a retry reuses the key', (tester) async {
      final posts = await open(tester, (_) async => failure('CONFLICT_STATE', 409));
      await fill(tester);
      for (var attempt = 0; attempt < 2; attempt += 1) {
        await tester.tap(find.text('Review change'));
        await tester.pumpAndSettle();
        await tester.tap(find.text('Apply change'));
        await tester.pumpAndSettle();
      }
      expect(find.text('Confirmed by the server'), findsNothing);
      expect(find.text('refused'), findsOneWidget);
      expect(posts, hasLength(2));
      expect(posts.first.headers['Idempotency-Key'], posts.last.headers['Idempotency-Key']);
    });
  });

  group('record an adjustment', () {
    testWidgets('needs the user, then shows only what the server recorded', (tester) async {
      final posts = <http.Request>[];
      final inner = api({'/v1/admin/users/USR-AAAAAAAAAAAA': _user});
      final session = await signedIn((request) async {
        if (request.method == 'POST') {
          posts.add(request);
          return envelope({
            'adjustment_id': 'ADJ-1',
            'user_id': 'USR-AAAAAAAAAAAA',
            'recorded_total': money(315400, '₹3,154.00'),
          }, status: 201);
        }
        return inner(request);
      });
      await pumpPage(tester, AdjustmentPage(services: AppServices(session)));
      await tester.tap(find.text('Review adjustment'));
      await tester.pumpAndSettle();
      expect(find.text('Look up the user first.'), findsOneWidget);
      await tester.enterText(find.widgetWithText(TextField, 'User ID'), 'USR-AAAAAAAAAAAA');
      await tester.tap(find.text('Look up'));
      await tester.pumpAndSettle();
      await tester.enterText(find.widgetWithText(TextField, 'Amount (₹)'), '1000');
      await tester.enterText(
        find.widgetWithText(TextField, 'Case or ticket ID (optional)'),
        'TKT-12345678',
      );
      await tester.enterText(
        find.widgetWithText(TextField, 'Message for the user (optional)'),
        'Correction.',
      );
      await tester.tap(find.text('Review adjustment'));
      await tester.pumpAndSettle();
      expect(find.textContaining('Result: ₹3,154'), findsOneWidget);
      expect(posts, isEmpty);
      await tester.tap(find.text('Record adjustment'));
      await tester.pumpAndSettle();
      expect(posts.single.url.path, '/v1/admin/adjustments');
      final body = jsonDecode(posts.single.body) as Map<String, dynamic>;
      expect(body['kind'], 'DELTA');
      expect(body['amount_paise'], 100000);
      expect(body['case_id'], 'TKT-12345678');
      expect(body['reason'], 'Correction.');
      expect(posts.single.headers['Idempotency-Key'], isNotEmpty);
      expect(find.text('Recorded by the server'), findsOneWidget);
    });
  });

  group('freezes and blocks', () {
    test('only the actions the server accepts are offered', () {
      expect(freezeActionsFor('USER', 'ACTIVE'), ['FREEZE', 'BLOCK']);
      expect(freezeActionsFor('USER', 'FROZEN'), ['UNFREEZE', 'BLOCK']);
      expect(freezeActionsFor('USER', 'BLOCKED'), ['UNBLOCK']);
      expect(freezeActionsFor('USER', 'DELETED'), isEmpty);
      expect(freezeActionsFor('ORDER', 'VERIFYING'), ['FREEZE']);
      expect(freezeActionsFor('ORDER', 'FROZEN'), ['UNFREEZE']);
      expect(freezeActionsFor('ORDER', 'COMPLETED'), isEmpty);
      expect(freezeActionsFor('LISTING', 'PUBLISHED'), ['FREEZE']);
      expect(freezeActionsFor('LISTING', 'FROZEN'), isEmpty);
    });

    testWidgets('a freeze shows target and effect, then needs reason and confirmation', (
      tester,
    ) async {
      final posts = <http.Request>[];
      final session = await signedIn((request) async {
        if (request.method == 'POST') {
          posts.add(request);
          return envelope({
            'subject_type': 'USER',
            'subject_id': 'USR-AAAAAAAAAAAA',
            'action': 'FREEZE',
            'changed': true,
            'status': 'FROZEN',
          });
        }
        return api({
          '/v1/admin/users': {
            'items': [
              {..._user, 'status': 'ACTIVE'},
            ],
          },
        })(request);
      });
      await pumpPage(tester, FreezesPage(services: AppServices(session)));
      await tester.tap(find.text('USR-AAAAAAAAAAAA'));
      await tester.pumpAndSettle();
      await tester.ensureVisible(find.text('Freeze account'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Freeze account'));
      await tester.pumpAndSettle();
      expect(find.textContaining('Financial actions stop'), findsOneWidget);
      await tester.tap(find.text('Submit'));
      await tester.pumpAndSettle();
      expect(find.text('Enter reason.'), findsOneWidget);
      await tester.enterText(find.widgetWithText(TextField, 'Reason'), 'Investigation.');
      await tester.tap(find.text('Submit'));
      await tester.pumpAndSettle();
      expect(posts, isEmpty);
      await tester.tap(find.text('Confirm'));
      await tester.pumpAndSettle();
      final body = jsonDecode(posts.single.body) as Map<String, dynamic>;
      expect(body, {
        'subject_type': 'USER',
        'subject_id': 'USR-AAAAAAAAAAAA',
        'action': 'FREEZE',
        'reason': 'Investigation.',
      });
    });
  });

  group('records', () {
    testWidgets('a case keeps verified facts, submissions and open questions apart', (
      tester,
    ) async {
      final order = {
        'order_id': 'ORD-1',
        'status': 'UNDER_REVIEW',
        'amount': money(200000, '₹2,000.00'),
        'buyer_id': 'USR-B',
        'seller_id': 'USR-S',
        'product_id': 'PRD-1',
        'payment': null,
        'settlement': null,
        'evidence': [
          {
            'evidence_id': 'EVD-1',
            'role': 'BUYER',
            'status': 'ACCEPTED',
            'utr_reference': 'ABCDEF',
            'amount_claimed': money(200000, '₹2,000.00'),
          },
        ],
        'verifications': <Object>[],
        'review_cases': <Object>[],
        'history': <Object>[],
      };
      final session = await signedIn(
        api({
          '/v1/admin/payment-review-cases/PRC-1': {
            'case': {
              'case_id': 'PRC-1',
              'status': 'OPEN',
              'reasons': ['UTR_MISMATCH'],
              'priority': 10,
            },
            'order': order,
          },
        }),
      );
      await pumpPage(tester, CasePage(caseId: 'PRC-1', services: AppServices(session)));
      expect(find.text('Unresolved'), findsOneWidget);
      expect(find.text('Utr mismatch'), findsOneWidget);
      expect(find.text('Submitted by the parties'), findsOneWidget);
      expect(find.text('Not proof of payment'), findsOneWidget);
      expect(find.text('No verified payment is recorded for this order.'), findsOneWidget);
      // A UTR is a party's text: shown exactly, never reworded as if it were a code.
      expect(find.text('ABCDEF'), findsOneWidget);
    });

    testWidgets('a closed case offers no decision', (tester) async {
      final session = await signedIn(
        api({
          '/v1/admin/payment-review-cases/PRC-1': {
            'case': {'case_id': 'PRC-1', 'status': 'RESOLVED_VERIFIED', 'reasons': <Object>[]},
            'order': {'order_id': 'ORD-1', 'buyer_id': 'U', 'seller_id': 'S'},
          },
        }),
      );
      await pumpPage(tester, CasePage(caseId: 'PRC-1', services: AppServices(session)));
      expect(find.text('Decide payment'), findsNothing);
      expect(find.text('Actions'), findsNothing);
    });

    testWidgets('a ticket shows the conversation and a closed one takes no reply', (tester) async {
      final session = await signedIn(
        api({
          '/v1/admin/support/tickets/TKT-1': {
            'ticket_id': 'TKT-1',
            'subject': 'Payment help',
            'status': 'CLOSED',
            'priority': 'HIGH',
            'category': 'PAYMENT',
            'source': 'APP',
            'user_id': 'USR-1',
            'created_at': '2026-10-01T00:00:00Z',
            'last_message_at': null,
            'messages': [
              {
                'message_id': 'MSG-1',
                'author_type': 'USER',
                'author_staff_id': null,
                'attachments': <Object>[],
                'revisions': [
                  {'revision_no': 1, 'body': 'I paid twice.', 'created_at': '2026-10-01T00:00:00Z'},
                ],
              },
            ],
          },
        }),
      );
      await pumpPage(tester, TicketPage(ticketId: 'TKT-1', services: AppServices(session)));
      expect(find.text('I paid twice.'), findsOneWidget);
      expect(find.text('This ticket is closed.'), findsOneWidget);
      expect(find.text('Send reply'), findsNothing);
    });

    test('a row offers only its eligible actions, filled from the row', () {
      final actions = screenById('reviews').actions;
      final visible = rowActionsFor(actions, {'review_id': 'RVW-1', 'status': 'VISIBLE'}, const {});
      expect(visible.map((a) => a.label), ['Hide a review']);
      final hidden = rowActionsFor(actions, {'review_id': 'RVW-1', 'status': 'HIDDEN'}, const {});
      expect(hidden.map((a) => a.label), ['Unhide a review']);
      final reports = screenById('reports').actions;
      expect(rowActionsFor(reports, {'case_id': null, 'status': 'OPEN'}, const {}), isEmpty);
    });

    test('a row copies IDs, never its own reason, into a new decision', () {
      final action = screenById('penalties').actions.first;
      final row = {'incident_id': 'FUI-1', 'reason': 'An earlier reason'};
      expect(rowPrefill(action, row), {'incident_id': 'FUI-1'});
    });
  });

  group('configuration and refunds', () {
    testWidgets('configuration is readable, with no raw data and fixed items locked', (
      tester,
    ) async {
      final session = await signedIn(api());
      await pumpPage(tester, ConfigPage(services: AppServices(session)));
      expect(find.text('Pooled resale capacity'), findsOneWidget);
      expect(find.textContaining('{'), findsNothing);
      await tester.tap(find.text('Remote configuration').first);
      await tester.pumpAndSettle();
      expect(find.text('Capacity model'), findsOneWidget);
      await tester.tap(find.text('Policies').first);
      await tester.pumpAndSettle();
      expect(find.text('Fixed'), findsOneWidget);
      expect(find.text('Change in Rewards'), findsOneWidget);
    });

    testWidgets('a flag change shows previous and proposed values and sends the opposite', (
      tester,
    ) async {
      final posts = <http.Request>[];
      final inner = api();
      final session = await signedIn((request) async {
        if (request.method == 'POST') {
          posts.add(request);
          return envelope({'key': 'FEATURE_FLAG_POOLED_RESALE_CAPACITY', 'version': 4});
        }
        return inner(request);
      });
      await pumpPage(tester, ConfigPage(services: AppServices(session)));
      await tester.tap(find.text('Turn on'));
      await tester.pumpAndSettle();
      expect(find.text('Current value'), findsOneWidget);
      expect(find.text('Proposed value'), findsOneWidget);
      await tester.enterText(find.widgetWithText(TextField, 'Reason'), 'Legal approved.');
      await tester.tap(find.text('Submit'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Confirm'));
      await tester.pumpAndSettle();
      final body = jsonDecode(posts.single.body) as Map<String, dynamic>;
      expect(body['value'], isTrue);
      expect(body['key'], 'FEATURE_FLAG_POOLED_RESALE_CAPACITY');
    });

    testWidgets('refund reversals are a form and whole-only kinds send no amount', (tester) async {
      final posts = <http.Request>[];
      final session = await signedIn((request) async {
        if (request.method == 'POST') {
          posts.add(request);
          return envelope({'refund_id': 'RFD-1', 'status': 'RESOLVED', 'adjustments': <Object>[]});
        }
        return envelope({'refund_id': 'RFD-1', 'status': 'REFUND_VERIFIED'});
      });
      await pumpPage(
        tester,
        ScreenPage(
          spec: screenById('refund'),
          services: AppServices(session),
          params: const {'refund_id': 'RFD-1'},
        ),
      );
      await tester.tap(find.text('Complete with reversals'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Referral commission'));
      await tester.tap(find.text('Purchase reward'));
      await tester.pumpAndSettle();
      await tester.enterText(find.widgetWithText(TextField, 'Amount (₹)'), '129');
      await tester.enterText(find.widgetWithText(TextField, 'Reason'), 'Refund verified.');
      await tester.ensureVisible(find.text('Submit'));
      await tester.tap(find.text('Submit'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Confirm'));
      await tester.pumpAndSettle();
      final body = jsonDecode(posts.single.body) as Map<String, dynamic>;
      expect(body['reversals'], [
        {'kind': 'REFERRAL_COMMISSION'},
        {'kind': 'PURCHASE_REWARD', 'amount_paise': 12900},
      ]);
    });
  });

  group('users', () {
    testWidgets('a profile holds no secrets and masks the phone number', (tester) async {
      final session = await signedIn(api({'/v1/admin/users/USR-AAAAAAAAAAAA': _user}));
      await pumpPage(tester, UserPage(userId: 'USR-AAAAAAAAAAAA', services: AppServices(session)));
      expect(find.text('••••4321'), findsOneWidget);
      expect(find.textContaining('password', findRichText: true), findsNothing);
    });

    testWidgets('the phone layout uses record cards, not a table', (tester) async {
      final session = await signedIn(
        api({
          '/v1/admin/users': {
            'items': [_user],
          },
        }),
      );
      await pumpPage(
        tester,
        ScreenPage(spec: screenById('users'), services: AppServices(session)),
        size: phone,
      );
      expect(find.byType(DataTable), findsNothing);
      expect(find.text('USR-AAAAAAAAAAAA'), findsOneWidget);
    });

    testWidgets('a public ID has a copy button that copies it (D-153)', (tester) async {
      final copied = <String>[];
      tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(SystemChannels.platform, (
        call,
      ) async {
        if (call.method == 'Clipboard.setData') {
          copied.add((call.arguments as Map)['text'] as String);
        }
        return null;
      });
      addTearDown(
        () => tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(
          SystemChannels.platform,
          null,
        ),
      );
      final session = await signedIn(
        api({
          '/v1/admin/users': {
            'items': [_user],
          },
        }),
      );
      await pumpPage(
        tester,
        ScreenPage(spec: screenById('users'), services: AppServices(session)),
        size: phone,
      );
      await tester.tap(find.byTooltip('Copy USR-AAAAAAAAAAAA'));
      await tester.pump();
      expect(copied, ['USR-AAAAAAAAAAAA']);
      expect(find.text('Copied USR-AAAAAAAAAAAA'), findsOneWidget);
      expect(isCopyableId('ORD-BHQE382SD265'), isTrue);
      expect(isCopyableId('ACTIVE'), isFalse);
    });

    testWidgets('a wide layout uses a table', (tester) async {
      final session = await signedIn(
        api({
          '/v1/admin/users': {
            'items': [_user],
          },
        }),
      );
      await pumpPage(tester, ScreenPage(spec: screenById('users'), services: AppServices(session)));
      expect(find.byType(DataTable), findsOneWidget);
    });
  });

  group('money text', () {
    test('rupees become exact paise', () {
      expect(parseRupees('1250.50'), 125050);
      expect(parseRupees('0.07'), 7);
      expect(parseRupees('1,00,000'), 10000000);
      expect(parseRupees('₹5'), 500);
      expect(parseRupees('-5'), isNull);
      expect(parseRupees('-5', signed: true), -500);
      expect(parseRupees('+5.5', signed: true), 550);
      expect(parseRupees('1.234'), isNull);
      expect(parseRupees('abc'), isNull);
    });

    test('a preview reads like the server\'s own figures', () {
      expect(formatPaise(215400), '₹2,154');
      expect(formatPaise(10000000), '₹1,00,000');
      expect(formatPaise(123456789), '₹12,34,567.89');
      expect(formatPaise(-10050), '-₹100.50');
      expect(formatPaise(7), '₹0.07');
    });

    test('codes read as words; text and identifiers stay exact', () {
      expect(displayField('status', 'AWAITING_SELLER_EVIDENCE'), 'Awaiting seller evidence');
      expect(displayField('utr_reference', 'ABCDEF'), 'ABCDEF');
      expect(displayField('body', 'GOOD'), 'GOOD');
      expect(displayValue(money(100, '₹1.00')), '₹1.00');
      expect(displayValue(true), 'Yes');
    });
  });
}
