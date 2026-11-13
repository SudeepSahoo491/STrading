/// The STrading Super Admin app: a separate application from the consumer app (D-083 item 4).
/// A build without a valid configuration shows a notice and contacts nothing.
library;

import 'package:flutter/material.dart';

import 'core/api_client.dart';
import 'core/config.dart';
import 'core/iap.dart';
import 'core/identity.dart';
import 'core/platform_security.dart';
import 'core/session.dart';
import 'features/app.dart';

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  final (config, problem) = AppConfig.fromEnvironment();
  if (config == null) {
    runApp(_Notice(problem ?? 'This build is not configured.'));
    return;
  }
  final IdentityProviders identity;
  IapTokens? iap;
  try {
    final iapClientId = config.iapClientId;
    if (iapClientId != null) {
      iap = IapTokens(await CredentialManagerAccounts.start(iapClientId));
    }
    identity = await FirebaseIdentity.connect(config, iap: iap);
  } on IdentityFailure catch (failure) {
    runApp(_Notice(failure.message));
    return;
  }
  const security = ChannelPlatformSecurity();
  final transport = ApiTransport(config.apiBaseUrl, iap: iap);
  runApp(
    SuperAdminApp(
      transport: transport,
      security: security,
      identity: identity,
      session: SessionManager(transport, security),
    ),
  );
}

class _Notice extends StatelessWidget {
  const _Notice(this.message);

  final String message;

  @override
  Widget build(BuildContext context) => MaterialApp(
    home: Scaffold(
      body: Center(
        child: Padding(padding: const EdgeInsets.all(24), child: Text(message)),
      ),
    ),
  );
}
