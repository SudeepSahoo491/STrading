/// The Message Box placeholder: it holds the navigation structure only; the Message Box
/// is built by its own feature gate.
library;

import 'package:flutter/material.dart';
import 'package:go_router/go_router.dart';
import 'package:material_symbols_icons/symbols.dart';

import '../design/design.dart';
import 'routes.dart';

class MessageBoxPlaceholderPage extends StatelessWidget {
  const MessageBoxPlaceholderPage({super.key});

  @override
  Widget build(BuildContext context) {
    return ClayScope(
      child: Scaffold(
        appBar: StSubPageTopBar(
          title: 'Message Box',
          leadingIcon: Symbols.arrow_back_rounded,
          leadingLabel: 'Back',
          onLeading: () => context.canPop() ? context.pop() : context.go(Routes.home),
        ),
        body: const SizedBox.expand(),
      ),
    );
  }
}
