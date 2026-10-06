/// Foundation placeholders for the tab roots and the Message Box. They hold the
/// navigation structure only; each screen is built by its own feature phase.
library;

import 'package:flutter/material.dart';
import 'package:go_router/go_router.dart';
import 'package:material_symbols_icons/symbols.dart';

import '../design/design.dart';
import 'routes.dart';

class TabPlaceholderPage extends StatelessWidget {
  const TabPlaceholderPage({required this.title, this.content, super.key});

  final String title;

  /// Foundation-level content only (MY carries "Sign out" until the MY phase).
  final Widget? content;

  @override
  Widget build(BuildContext context) {
    return ClayScope(
      child: Scaffold(
        appBar: StTabTopBar(
          title: title,
          messageBox: StFloatingIconButton(
            icon: Symbols.inbox_rounded,
            semanticLabel: 'Message Box',
            onPressed: () => context.push(Routes.messageBox),
          ),
        ),
        body: content == null
            ? const SizedBox.expand()
            : Align(
                alignment: Alignment.topLeft,
                child: Padding(
                  padding: EdgeInsets.all(Space.pageMargin(MediaQuery.sizeOf(context).width)),
                  child: content,
                ),
              ),
      ),
    );
  }
}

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
