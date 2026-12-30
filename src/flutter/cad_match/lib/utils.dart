import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

/// Dark clock and battery for the light pages, which are most of them.
///
/// Without it a page with no app bar keeps the colours of the page shown before.
/// App bars set their own.
Widget withDarkStatusBar(BuildContext context, Widget? child) {
  return AnnotatedRegion<SystemUiOverlayStyle>(
    value: SystemUiOverlayStyle.dark,
    child: child ?? const SizedBox.shrink(),
  );
}

class AppColors {
  // Colori primari e secondari
  static const Color primary = Color(0xFF306BAC);
  static const Color secondary = Color(0xFF6F9CEB);

  // Sfondi
  static const Color backgroundColor = Color(0xFFF5F5F5); // Grigio molto chiaro
  static const Color cardBackground = Color(0xFFFFFFFF); // Bianco
  static const Color textFieldBackground = Color(0xFFEEEEEE); // Grigio chiaro

  // Testi
  static const Color textPrimary = Color(
    0xFF212121,
  ); // Grigio scuro (quasi nero)
  static const Color textSecondary = Color(0xFF616161); // Grigio medio-scuro
  static const Color textHint = Color(0xFF9E9E9E); // Grigio per i placeholder
  static const Color buttonText = Color(
    0xFFFFFFFF,
  ); // Bianco per il testo dei bottoni

  // Altri elementi UI
  static const Color unselected = Color(
    0xFFBDBDBD,
  ); // Grigio per elementi non selezionati
  static Color filterChipColor = primary.withAlpha(
    51,
  ); // Colore per i filtri selezionati
  static Color rowBoxColor = primary.withAlpha(
    26,
  ); // Colore per il box delle righe
  static const Color unselectedSemiTransparent = Color(
    0x99BDBDBD,
  ); // Grigio semi-trasparente per elementi non selezionati
  static const Color boxborder = Color(
    0x1A000000,
  ); // Bordo nero con bassa opacità
  static const Color buttonTextSemiTransparent = Color(
    0x99FFFFFF,
  ); // Bianco semi-trasparente
  static const Color shadows = Colors.black12; // Ombre leggere
  static const Color blackOverlay = Color(0x80000000); // Nero semi-trasparente

  // Colori semantici
  static const Color error = Color(0xFFD94451); // Rosso per errori
  static const Color success = Color(0xFF03A411); // Verde per successi
  static const Color warning = Color(0xFFFFDB3B); // Giallo per avvisi
  static const Color warningText = Color(
    0xFF8A5A00,
  ); // Il giallo non si legge su sfondo chiaro
}

Widget buildButton(
  String title, {
  required VoidCallback? onPressed,
  Color? color,
  bool isLoading = false,
}) {
  return SizedBox(
    height: 55,
    child: ElevatedButton(
      onPressed: isLoading ? null : onPressed,
      style: ElevatedButton.styleFrom(
        backgroundColor: color ?? AppColors.primary,
        foregroundColor: AppColors.buttonText,
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(30), // Bordo più arrotondato
        ),
      ),
      child: isLoading
          ? const SizedBox(
              height: 24,
              width: 24,
              child: CircularProgressIndicator(
                color: Colors.white,
                strokeWidth: 3,
              ),
            )
          : Text(
              title,
              style: const TextStyle(fontSize: 16, fontWeight: FontWeight.bold),
            ),
    ),
  );
}

/// Costruisce un TextButton con lo stile per i link (es. "Forgot Password").
Widget buildTextButton(String title, {required VoidCallback onPressed}) {
  return TextButton(
    onPressed: onPressed,
    style: TextButton.styleFrom(
      foregroundColor: AppColors.secondary,
      padding: const EdgeInsets.symmetric(vertical: 8),
    ),
    child: Text(title, style: const TextStyle(fontWeight: FontWeight.bold)),
  );
}

String getStatusString(int status) {
  switch (status) {
    case 2:
      return 'Completed';
    case 1:
      return 'Processing';
    case 0:
      return 'Received';
    default:
      return 'Error';
  }
}

void showMessage(BuildContext context, String message, {bool isError = true}) {
  ScaffoldMessenger.of(context).showSnackBar(
    SnackBar(
      content: Text(
        message,
        style: const TextStyle(color: AppColors.buttonText),
      ),
      backgroundColor: isError ? AppColors.error : AppColors.success,
      behavior: SnackBarBehavior.floating,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
    ),
  );
}

/// Ask before doing something. [onConfirm] runs after the dialog has closed, so
/// it may navigate freely; if it throws, the user is told.
Future<void> showConfirmationDialog(
  BuildContext context,
  String message,
  FutureOr<void> Function() onConfirm, {
  String title = 'Confirm Deletion',
  String confirmText = 'Delete',
  String cancelText = 'Cancel',
}) async {
  final confirmed = await showDialog<bool>(
    context: context,
    builder: (dialogContext) => AlertDialog(
      title: Text(title, style: const TextStyle(color: AppColors.textPrimary)),
      content: Text(
        message,
        style: const TextStyle(color: AppColors.textSecondary),
      ),
      backgroundColor: AppColors.cardBackground,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
      actions: [
        TextButton(
          onPressed: () => Navigator.of(dialogContext).pop(false),
          style: TextButton.styleFrom(foregroundColor: AppColors.textPrimary),
          child: Text(cancelText),
        ),
        TextButton(
          onPressed: () => Navigator.of(dialogContext).pop(true),
          style: TextButton.styleFrom(foregroundColor: AppColors.error),
          child: Text(confirmText),
        ),
      ],
    ),
  );
  if (confirmed != true) return;
  try {
    await onConfirm();
  } catch (error) {
    debugPrint('Confirmed action failed: $error');
    if (context.mounted) showMessage(context, 'Something went wrong. Retry.');
  }
}

/// Costruisce una card rettangolare per un elemento nella lista delle scansioni.
Widget buildScanListItem({
  required String title,
  required String subtitle,
  required VoidCallback onTap,
  IconData? statusIcon,
  Color? statusIconColor,
}) {
  return Container(
    margin: const EdgeInsets.symmetric(horizontal: 24, vertical: 8),
    decoration: BoxDecoration(
      color: AppColors.cardBackground,
      borderRadius: BorderRadius.circular(16),
      boxShadow: [
        BoxShadow(
          color: AppColors.shadows,
          blurRadius: 10,
          offset: const Offset(0, 4),
        ),
      ],
    ),
    child: Material(
      color: Colors.transparent,
      child: InkWell(
        splashColor: Colors.transparent,
        highlightColor: Colors.transparent,
        onTap: onTap,
        borderRadius: BorderRadius.circular(16),
        child: Padding(
          padding: const EdgeInsets.all(16.0),
          child: Row(
            children: [
              // Icona a sinistra
              Container(
                padding: const EdgeInsets.all(12),
                decoration: BoxDecoration(
                  color: AppColors.rowBoxColor,
                  borderRadius: BorderRadius.circular(12),
                ),
                child: Icon(
                  statusIcon ?? Icons.qr_code_scanner_rounded,
                  color: statusIconColor ?? AppColors.primary,
                ),
              ),
              const SizedBox(width: 16),
              // Titolo e sottotitolo
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      title,
                      style: const TextStyle(
                        color: AppColors.textPrimary,
                        fontSize: 16,
                        fontWeight: FontWeight.bold,
                      ),
                      overflow: TextOverflow.ellipsis,
                    ),
                    const SizedBox(height: 4),
                    Text(
                      subtitle,
                      style: const TextStyle(
                        color: AppColors.textSecondary,
                        fontSize: 14,
                      ),
                      overflow: TextOverflow.ellipsis,
                    ),
                  ],
                ),
              ),
              const SizedBox(width: 16),
              // Icona a destra
              const Icon(
                Icons.arrow_forward_ios_rounded,
                color: AppColors.unselected,
                size: 16,
              ),
            ],
          ),
        ),
      ),
    ),
  );
}
