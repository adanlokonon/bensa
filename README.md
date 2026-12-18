#  BENSA — Bourse, Stage et Emploi en Agronomie

**BENSA** (Bourse Emploi Numérique au Service des Africains) est une plateforme web qui met en relation
les **entreprises agricoles** et les **étudiants en agronomie** au Bénin, en Côte d'Ivoire et au Togo.

Développée par **CODEMASTER** (Salomon ADANLOKONON Jesukpégo).

---

## 📋 Sommaire

1. [Fonctionnalités](#-fonctionnalités)
2. [Stack technique](#-stack-technique)
3. [Structure du projet](#-structure-du-projet)
4. [Installation locale](#-installation-locale)
5. [Configuration](#-configuration)
6. [Règles métier](#-règles-métier)
7. [Déploiement sur Render](#-déploiement-sur-render)
8. [Sécurité](#-sécurité)
9. [Roadmap](#-roadmap)
10. [Contact](#-contact)

---

## ✨ Fonctionnalités

### Espace étudiant — 100 % gratuit, à vie
- Inscription libre (Bénin, Côte d'Ivoire, Togo)
- Dépôt de CV via Cloudinary (visible 9 mois, renouvelable)
- Consultation des offres (emploi, stage, formation, bourse) publiées par les entreprises validées et par l'administration
- Candidature en ligne (CV + lettre de motivation selon les documents exigés par l'offre) avec suivi de statut (envoyée / vue / acceptée / rejetée)
- Accès aux vidéos de formation et aux bourses d'études

### Espace entreprise
- Inscription **avec registre de commerce** (validation immédiate par l'administration) **ou sans registre** (compte actif sous 4 mois, avec rappels automatiques à J-30, J-7 et J-1, puis suspension si le registre n'est toujours pas envoyé)
- Régularisation à tout moment via l'envoi du registre de commerce
- Publication d'offres (durée de vie 3 mois, prolongeable)
- Banque de CV filtrable par niveau d'études
- Tableau de bord : offres publiées, candidatures reçues, messages système, statut du compte

### Carte & recherche
- Carte de géolocalisation des entreprises inscrites
- Recherche par pays, ville ou mot-clé (API `/api/recherche`)

### Administration
- Validation / rejet / activation / désactivation des comptes entreprise
- Publications plateforme (offres, bourses, formations) visibles par tous
- Mise en ligne de vidéos de formation
- Archivage des offres, accès sécurisé aux registres de commerce
- Journal des actions d'administration

### Conformité & cycle de vie des données
- Suppression de compte par **anonymisation** (conformité loi béninoise n°2017-20 / APDP), pas de suppression brute
- Nettoyage automatique des contenus expirés (offres, vidéos, CV) protégé par un verrou PostgreSQL (`pg_advisory_lock`) pour fonctionner en toute sécurité avec plusieurs workers Gunicorn

---

## 🛠 Stack technique

- **Backend** : Python 3.11+ / Flask 3
- **ORM** : SQLAlchemy (Flask-SQLAlchemy)
- **Base de données** : PostgreSQL (Supabase, pooler de connexions)
- **Sécurité** : Flask-WTF (CSRF), Werkzeug (hachage de mot de passe), Flask-Limiter (anti-bruteforce)
- **Stockage fichiers** : Cloudinary (CV, lettres de motivation, registres de commerce, vidéos de formation — livraison en `resource_type=raw`/`video`)
- **Templates** : Jinja2
- **Frontend** : HTML5 + CSS externe (aucun framework JS imposé)
- **Déploiement** : Gunicorn + Render.com

---

## 📂 Structure du projet
