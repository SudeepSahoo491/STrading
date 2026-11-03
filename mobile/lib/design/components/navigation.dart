/// Navigation chrome (design system §11): the bottom bar (phones), the rail
/// (600 dp and wider) and the top bars. The active destination sits on an elevated
/// Cyprus pill with a filled icon and a bold Cyprus label; inactive ones are outlined.
library;

import 'package:flutter/material.dart';

import '../clay/clay_surface.dart';
import '../tokens/colors.dart';
import '../tokens/depth.dart';
import '../tokens/spacing.dart';
import '../tokens/typography.dart';
import 'buttons.dart';

class StNavDestination {
  const StNavDestination({required this.label, required this.icon});

  /// One word (HOME, BUY, SELL, TEAM, MY rendered in sentence case).
  final String label;
  final IconData icon;
}

class StNavBar extends StatelessWidget {
  const StNavBar({required this.destinations, required this.selectedIndex, required this.onSelected, super.key});

  final List<StNavDestination> destinations;
  final int selectedIndex;
  final ValueChanged<int> onSelected;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    return DecoratedBox(
      decoration: BoxDecoration(
        color: colors.surface,
        borderRadius: const BorderRadius.vertical(top: Radius.circular(Radii.lg)),
        boxShadow: [
          BoxShadow(color: colors.hairline, offset: const Offset(0, -1)),
          BoxShadow(
            color: const Color(0xFF3C321E).withValues(alpha: 0.06),
            offset: const Offset(0, -6),
            blurRadius: 16,
          ),
        ],
      ),
      child: SafeArea(
        top: false,
        child: SizedBox(
          height: Sizes.navBar,
          child: Row(
            children: [
              for (var i = 0; i < destinations.length; i++)
                Expanded(
                  child: _NavItem(
                    destination: destinations[i],
                    selected: i == selectedIndex,
                    onTap: () => onSelected(i),
                    index: i,
                    count: destinations.length,
                  ),
                ),
            ],
          ),
        ),
      ),
    );
  }
}

class StNavRail extends StatelessWidget {
  const StNavRail({required this.destinations, required this.selectedIndex, required this.onSelected, super.key});

  final List<StNavDestination> destinations;
  final int selectedIndex;
  final ValueChanged<int> onSelected;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    return ColoredBox(
      color: colors.surface,
      child: SafeArea(
        right: false,
        child: SizedBox(
          width: 88,
          child: Column(
            mainAxisAlignment: MainAxisAlignment.center,
            children: [
              for (var i = 0; i < destinations.length; i++)
                SizedBox(
                  height: Sizes.navBar,
                  child: _NavItem(
                    destination: destinations[i],
                    selected: i == selectedIndex,
                    onTap: () => onSelected(i),
                    index: i,
                    count: destinations.length,
                  ),
                ),
            ],
          ),
        ),
      ),
    );
  }
}

class _NavItem extends StatelessWidget {
  const _NavItem({
    required this.destination,
    required this.selected,
    required this.onTap,
    required this.index,
    required this.count,
  });

  final StNavDestination destination;
  final bool selected;
  final VoidCallback onTap;
  final int index;
  final int count;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final iconColor = selected ? colors.onPrimary : colors.textSecondary;
    final icon = Icon(destination.icon, size: 22, color: iconColor, fill: selected ? 1 : 0);
    return Semantics(
      container: true,
      button: true,
      selected: selected,
      label: '${destination.label}, tab ${index + 1} of $count',
      onTap: onTap,
      excludeSemantics: true,
      child: Material(
        type: MaterialType.transparency,
        child: InkWell(
          onTap: onTap,
          splashFactory: NoSplash.splashFactory,
          child: Column(
            mainAxisAlignment: MainAxisAlignment.center,
            children: [
              SizedBox(
                width: 56,
                height: 32,
                child: selected
                    ? ClaySurface(
                        level: ClayLevel.elevated,
                        onPrimary: true,
                        color: colors.primary,
                        borderRadius: Radii.pill,
                        child: Center(child: icon),
                      )
                    : Center(child: icon),
              ),
              const SizedBox(height: 3),
              Text(
                destination.label,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: AppType.labelS.copyWith(
                  fontSize: 11,
                  color: selected ? colors.primary : colors.textSecondary,
                  fontWeight: selected ? FontWeight.w600 : FontWeight.w500,
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

/// The tab-root top bar: a title on the left and the Message Box button on the right.
class StTabTopBar extends StatelessWidget implements PreferredSizeWidget {
  const StTabTopBar({required this.title, required this.messageBox, super.key});

  final String title;
  final Widget messageBox;

  @override
  Size get preferredSize => const Size.fromHeight(Sizes.topBarRoot);

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    return SafeArea(
      bottom: false,
      child: SizedBox(
        height: Sizes.topBarRoot,
        child: Padding(
          padding: const EdgeInsets.only(left: Space.s4, right: Space.s2),
          child: Row(
            children: [
              Expanded(
                child: Semantics(
                  header: true,
                  child: Text(title, style: AppType.titleL.copyWith(color: colors.textPrimary)),
                ),
              ),
              messageBox,
            ],
          ),
        ),
      ),
    );
  }
}

/// The sub-page top bar: a floating back (or close) button and the title.
class StSubPageTopBar extends StatelessWidget implements PreferredSizeWidget {
  const StSubPageTopBar({
    required this.title,
    required this.leadingIcon,
    required this.leadingLabel,
    required this.onLeading,
    this.trailing,
    super.key,
  });

  final String title;
  final IconData leadingIcon;
  final String leadingLabel;
  final VoidCallback onLeading;

  /// An optional action on the right (for example the product detail's overflow).
  final Widget? trailing;

  @override
  Size get preferredSize => const Size.fromHeight(Sizes.topBar);

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    return SafeArea(
      bottom: false,
      child: SizedBox(
        height: Sizes.topBar,
        child: Row(
          children: [
            const SizedBox(width: Space.s1),
            StFloatingIconButton(icon: leadingIcon, semanticLabel: leadingLabel, onPressed: onLeading),
            const SizedBox(width: Space.s1),
            Expanded(
              child: Semantics(
                header: true,
                child: Text(title, style: AppType.titleM.copyWith(color: colors.textPrimary)),
              ),
            ),
            if (trailing != null) ...[trailing!, const SizedBox(width: Space.s1)],
          ],
        ),
      ),
    );
  }
}

/// HOME's tab-root top bar (screen spec §3 item 1): the identity block (username in
/// `title-m`, the UID in `mono-id` with copy on long-press, and `•••1234`) and the
/// Message Box button. Its height grows with the system text size so the block never
/// clips at 200 %.
class StIdentityTopBar extends StatelessWidget implements PreferredSizeWidget {
  const StIdentityTopBar({
    required this.username,
    required this.uid,
    required this.phoneLast4,
    required this.messageBox,
    required this.height,
    this.onCopyUid,
    super.key,
  });

  final String username;
  final String uid;

  /// The last four digits only (UI_SPEC global rules).
  final String phoneLast4;
  final Widget messageBox;
  final double height;

  /// Called on long-press of the UID (the caller copies it and confirms).
  final VoidCallback? onCopyUid;

  /// The bar height for the current text size: at least the 64 dp tab-root bar.
  static double heightFor(BuildContext context) {
    final scaler = MediaQuery.textScalerOf(context);
    final content = scaler.scale(24) + scaler.scale(20) + Space.s5;
    return content > Sizes.topBarRoot ? content : Sizes.topBarRoot;
  }

  @override
  Size get preferredSize => Size.fromHeight(height);

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final spokenUid = uid.split('').join(' ');
    return SafeArea(
      bottom: false,
      child: SizedBox(
        height: height,
        child: Padding(
          padding: const EdgeInsets.only(left: Space.s4, right: Space.s2),
          child: Row(
            children: [
              Expanded(
                // One focus target for the whole block (at least 48 dp tall): the
                // username as the heading, the UID read character by character and the
                // last four phone digits; long-press copies the UID.
                child: Semantics(
                  container: true,
                  header: true,
                  label: '$username, UID $spokenUid, Phone ending $phoneLast4',
                  hint: onCopyUid == null ? null : 'Double tap and hold to copy the UID',
                  onLongPress: onCopyUid,
                  excludeSemantics: true,
                  child: GestureDetector(
                    behavior: HitTestBehavior.opaque,
                    onLongPress: onCopyUid,
                    child: ConstrainedBox(
                      constraints: const BoxConstraints(minHeight: Sizes.touch),
                      child: Column(
                        mainAxisAlignment: MainAxisAlignment.center,
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text(
                            username,
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: AppType.titleM.copyWith(color: colors.textPrimary),
                          ),
                          Row(
                            children: [
                              Flexible(
                                child: Text(
                                  uid,
                                  maxLines: 1,
                                  overflow: TextOverflow.ellipsis,
                                  style: AppType.monoId.copyWith(color: colors.textSecondary),
                                ),
                              ),
                              const SizedBox(width: Space.s3),
                              Text('•••$phoneLast4', style: AppType.monoId.copyWith(color: colors.textSecondary)),
                            ],
                          ),
                        ],
                      ),
                    ),
                  ),
                ),
              ),
              messageBox,
            ],
          ),
        ),
      ),
    );
  }
}
