import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:strading/design/design.dart';
import 'package:strading/features/app_update/app_update.dart';

const _url = 'https://storage.googleapis.com/strading-apk/STrading.apk';

Map<String, Object?> _config({int? latest, int? minimum, String url = _url}) => {
  'maintenance': {'active': false, 'message': null, 'since': null},
  'app_update': latest == null
      ? null
      : {'latest_version_code': latest, 'minimum_version_code': minimum, 'download_url': url},
};

class _FakePlatform extends AppUpdatePlatform {
  _FakePlatform();

  final List<String> opened = [];
  bool canOpen = true;

  @override
  Future<int?> installedBuild() async => 3;

  @override
  Future<bool> openDownload(String url) async {
    opened.add(url);
    return canOpen;
  }
}

Future<_FakePlatform> _pump(WidgetTester tester, AppUpdateStatus status) async {
  final platform = _FakePlatform();
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        appUpdatePlatformProvider.overrideWithValue(platform),
        appUpdateProvider.overrideWith((ref) async => status),
      ],
      child: MaterialApp(
        theme: StradingTheme.light(),
        builder: (context, child) => AppUpdateGate(child: child!),
        home: const Scaffold(body: Text('Home screen')),
      ),
    ),
  );
  await tester.pump();
  await tester.pump();
  return platform;
}

void main() {
  group('decide', () {
    test('nothing published, or no installed build: no prompt', () {
      expect(AppUpdateStatus.decide(installed: 3, config: _config()).kind, AppUpdateKind.none);
      expect(AppUpdateStatus.decide(installed: null, config: _config(latest: 9, minimum: 9)).kind, AppUpdateKind.none);
    });

    test('older than the minimum: required; older than the latest: available; current: none', () {
      expect(AppUpdateStatus.decide(installed: 2, config: _config(latest: 4, minimum: 3)).kind, AppUpdateKind.required);
      expect(
        AppUpdateStatus.decide(installed: 3, config: _config(latest: 4, minimum: 3)).kind,
        AppUpdateKind.available,
      );
      expect(AppUpdateStatus.decide(installed: 4, config: _config(latest: 4, minimum: 3)).kind, AppUpdateKind.none);
    });

    test('a malformed answer or a non-https link never blocks the app', () {
      expect(AppUpdateStatus.decide(installed: 1, config: 'oops').kind, AppUpdateKind.none);
      expect(
        AppUpdateStatus.decide(installed: 1, config: _config(latest: 4, minimum: 4, url: 'http://x/a.apk')).kind,
        AppUpdateKind.none,
      );
      expect(
        AppUpdateStatus.decide(
          installed: 1,
          config: {
            'app_update': {'latest_version_code': '4'},
          },
        ).kind,
        AppUpdateKind.none,
      );
    });
  });

  testWidgets('required: only the update notice shows, and it opens the website download', (tester) async {
    final platform = await _pump(tester, const AppUpdateStatus(AppUpdateKind.required, downloadUrl: _url));
    expect(find.text(AppUpdateText.requiredTitle), findsOneWidget);
    expect(find.text('Home screen'), findsNothing);
    await tester.tap(find.text(AppUpdateText.download));
    await tester.pump();
    expect(platform.opened, [_url]);
  });

  testWidgets('available: a banner over the app that "Later" puts away', (tester) async {
    final platform = await _pump(tester, const AppUpdateStatus(AppUpdateKind.available, downloadUrl: _url));
    expect(find.text('Home screen'), findsOneWidget);
    expect(find.text(AppUpdateText.available), findsOneWidget);
    await tester.tap(find.text(AppUpdateText.update));
    await tester.pump();
    expect(platform.opened, [_url]);
    await tester.tap(find.text(AppUpdateText.later));
    await tester.pump();
    expect(find.text(AppUpdateText.available), findsNothing);
    expect(find.text('Home screen'), findsOneWidget);
  });

  testWidgets('a download that cannot open says where to get the update', (tester) async {
    final platform = _FakePlatform()..canOpen = false;
    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          appUpdatePlatformProvider.overrideWithValue(platform),
          appUpdateProvider.overrideWith(
            (ref) async => const AppUpdateStatus(AppUpdateKind.required, downloadUrl: _url),
          ),
        ],
        child: MaterialApp(
          theme: StradingTheme.light(),
          builder: (context, child) => AppUpdateGate(child: child!),
          home: const Scaffold(body: Text('Home screen')),
        ),
      ),
    );
    await tester.pump();
    await tester.pump();
    await tester.tap(find.text(AppUpdateText.download));
    await tester.pump();
    expect(find.text(AppUpdateText.openFailed), findsOneWidget);
  });

  testWidgets('no update: the app as it is', (tester) async {
    await _pump(tester, AppUpdateStatus.none);
    expect(find.text('Home screen'), findsOneWidget);
    expect(find.text(AppUpdateText.available), findsNothing);
  });
}
