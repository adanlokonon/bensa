"""
email_utils.py — Envoi d'emails transactionnels pour Bensa (Gmail SMTP)
------------------------------------------------------------------------
Nécessite dans le .env :
    EMAIL_ADDRESS=tonadresse@gmail.com
    EMAIL_APP_PASSWORD=xxxxxxxxxxxxxxxx   (mot de passe d'application Gmail,
                                            PAS ton mot de passe Gmail normal)
"""

import os
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart

SMTP_HOST = "smtp.gmail.com"
SMTP_PORT = 465  # SSL


def envoyer_email(destinataire: str, sujet: str, corps_html: str, corps_texte: str = "") -> bool:
    """
    Envoie un email HTML via Gmail SMTP.
    Retourne True si l'envoi a réussi, False sinon (ne lève jamais d'exception
    pour ne pas casser le flux applicatif — on logge l'erreur côté serveur).
    """
    expediteur = os.getenv("EMAIL_ADDRESS")
    mot_de_passe_app = os.getenv("EMAIL_APP_PASSWORD")

    if not expediteur or not mot_de_passe_app:
        print("[email_utils] EMAIL_ADDRESS ou EMAIL_APP_PASSWORD manquant dans le .env")
        return False

    msg = MIMEMultipart("alternative")
    msg["Subject"] = sujet
    msg["From"] = f"Bensa <{expediteur}>"
    msg["To"] = destinataire

    if corps_texte:
        msg.attach(MIMEText(corps_texte, "plain", "utf-8"))
    msg.attach(MIMEText(corps_html, "html", "utf-8"))

    try:
        with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, timeout=10) as serveur:
            serveur.login(expediteur, mot_de_passe_app)
            serveur.sendmail(expediteur, destinataire, msg.as_string())
        return True
    except Exception as e:
        print(f"[email_utils] Échec envoi email à {destinataire} : {e}")
        return False


def envoyer_email_reset(destinataire: str, nom_affichage: str, lien_reset: str) -> bool:
    """Envoie l'email de réinitialisation de mot de passe."""
    sujet = "Bensa — Réinitialisation de votre mot de passe"

    corps_html = f"""
    <div style="font-family: Arial, sans-serif; max-width: 480px; margin: auto;">
      <h2 style="color: #2e7d32;">Réinitialisation de mot de passe</h2>
      <p>Bonjour {nom_affichage},</p>
      <p>Vous avez demandé la réinitialisation de votre mot de passe sur Bensa.
         Cliquez sur le bouton ci-dessous pour choisir un nouveau mot de passe :</p>
      <p style="text-align: center; margin: 30px 0;">
        <a href="{lien_reset}"
           style="background:#2e7d32; color:#fff; padding:12px 24px;
                  text-decoration:none; border-radius:6px; display:inline-block;">
          Réinitialiser mon mot de passe
        </a>
      </p>
      <p style="font-size: 13px; color: #666;">
        Ce lien est valable 1 heure. Si vous n'êtes pas à l'origine de cette demande,
        ignorez simplement cet email — votre mot de passe actuel restera inchangé.
      </p>
      <p style="font-size: 13px; color: #999;">— L'équipe Bensa</p>
    </div>
    """

    corps_texte = (
        f"Bonjour {nom_affichage},\n\n"
        f"Vous avez demandé la réinitialisation de votre mot de passe sur Bensa.\n"
        f"Cliquez sur ce lien (valable 1 heure) : {lien_reset}\n\n"
        f"Si vous n'êtes pas à l'origine de cette demande, ignorez cet email.\n\n"
        f"— L'équipe Bensa"
    )

    return envoyer_email(destinataire, sujet, corps_html, corps_texte)
