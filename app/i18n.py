"""Translations of the default email texts.

Only defaults are translated: anything you've customized in the Emails editor
is sent exactly as you wrote it. Keys are the English defaults.
"""
LANGUAGES = {"en": "English", "es": "Español", "de": "Deutsch", "fr": "Français"}

_T = {
    "Welcome to {server_name}!": {
        "es": "¡Bienvenido a {server_name}!", "de": "Willkommen bei {server_name}!", "fr": "Bienvenue sur {server_name} !"},
    "Welcome, {friendly_name}! 🎬": {
        "es": "¡Bienvenido, {friendly_name}! 🎬", "de": "Willkommen, {friendly_name}! 🎬", "fr": "Bienvenue, {friendly_name} ! 🎬"},
    "You've been given access to {server_name}. Download the {media_app} app on your TV, phone, or computer, sign in, and start watching. If something's missing, ask for it on {request_app} and it'll show up automatically.": {
        "es": "Ya tienes acceso a {server_name}. Descarga la app de {media_app} en tu TV, teléfono u ordenador, inicia sesión y empieza a ver. Si falta algo, pídelo en {request_app} y aparecerá automáticamente.",
        "de": "Du hast jetzt Zugriff auf {server_name}. Lade die {media_app}-App auf deinen Fernseher, dein Handy oder deinen Computer, melde dich an und leg los. Fehlt dir etwas, frag es über {request_app} an, es erscheint dann automatisch.",
        "fr": "Vous avez maintenant accès à {server_name}. Téléchargez l'app {media_app} sur votre TV, téléphone ou ordinateur, connectez-vous et c'est parti. S'il manque quelque chose, demandez-le sur {request_app}, il apparaîtra automatiquement."},
    "{headline} — {media_title}": {"es": "{headline} — {media_title}", "de": "{headline} — {media_title}", "fr": "{headline} — {media_title}"},
    "Request received": {"es": "Solicitud recibida", "de": "Anfrage erhalten", "fr": "Demande reçue"},
    "Your request is pending approval.": {
        "es": "Tu solicitud está pendiente de aprobación.", "de": "Deine Anfrage wartet auf Freigabe.", "fr": "Votre demande est en attente de validation."},
    "Request approved!": {"es": "¡Solicitud aprobada!", "de": "Anfrage genehmigt!", "fr": "Demande acceptée !"},
    "Your request was approved and is being processed.": {
        "es": "Tu solicitud fue aprobada y se está procesando.", "de": "Deine Anfrage wurde genehmigt und wird bearbeitet.", "fr": "Votre demande a été acceptée et est en cours de traitement."},
    "Your request was automatically approved.": {
        "es": "Tu solicitud se aprobó automáticamente.", "de": "Deine Anfrage wurde automatisch genehmigt.", "fr": "Votre demande a été acceptée automatiquement."},
    "Now available!": {"es": "¡Ya disponible!", "de": "Jetzt verfügbar!", "fr": "Disponible !"},
    "Your request is now available to watch.": {
        "es": "Tu solicitud ya está disponible para ver.", "de": "Deine Anfrage ist jetzt verfügbar.", "fr": "Votre demande est maintenant disponible."},
    "Request declined": {"es": "Solicitud rechazada", "de": "Anfrage abgelehnt", "fr": "Demande refusée"},
    "Unfortunately your request was declined.": {
        "es": "Lo sentimos, tu solicitud fue rechazada.", "de": "Leider wurde deine Anfrage abgelehnt.", "fr": "Malheureusement, votre demande a été refusée."},
    "Request failed": {"es": "La solicitud falló", "de": "Anfrage fehlgeschlagen", "fr": "Échec de la demande"},
    "Something went wrong processing your request. An admin has been notified.": {
        "es": "Algo salió mal al procesar tu solicitud. Se ha avisado a un administrador.",
        "de": "Bei deiner Anfrage ist etwas schiefgelaufen. Ein Admin wurde benachrichtigt.",
        "fr": "Un problème est survenu lors du traitement de votre demande. Un administrateur a été prévenu."},
    "Request updated": {
        "es": "Solicitud actualizada", "de": "Anfrage geändert", "fr": "Demande modifiée"},
    "Your pending request was updated.": {
        "es": "Tu solicitud pendiente fue actualizada.", "de": "Deine ausstehende Anfrage wurde geändert.", "fr": "Votre demande en attente a été modifiée."},
    "Requested for you": {
        "es": "Solicitado para ti", "de": "Für dich angefragt", "fr": "Demandé pour vous"},
    "This was requested for you automatically.": {
        "es": "Esto se solicitó automáticamente para ti.", "de": "Das wurde automatisch für dich angefragt.", "fr": "Ceci a été demandé automatiquement pour vous."},
    "New issue reported": {
        "es": "Nuevo problema notificado", "de": "Neues Problem gemeldet", "fr": "Nouveau problème signalé"},
    "{user} reported a problem with {media_title}.": {
        "es": "{user} notificó un problema con {media_title}.", "de": "{user} hat ein Problem mit {media_title} gemeldet.", "fr": "{user} a signalé un problème avec {media_title}."},
    "New comment on an issue": {
        "es": "Nuevo comentario en un problema", "de": "Neuer Kommentar zu einem Problem", "fr": "Nouveau commentaire sur un problème"},
    "{user} commented on the issue with {media_title}.": {
        "es": "{user} comentó el problema con {media_title}.", "de": "{user} hat das Problem mit {media_title} kommentiert.", "fr": "{user} a commenté le problème avec {media_title}."},
    "Issue resolved": {
        "es": "Problema resuelto", "de": "Problem gelöst", "fr": "Problème résolu"},
    "The issue with {media_title} was marked as resolved.": {
        "es": "El problema con {media_title} se marcó como resuelto.", "de": "Das Problem mit {media_title} wurde als gelöst markiert.", "fr": "Le problème avec {media_title} a été marqué comme résolu."},
    "Issue reopened": {
        "es": "Problema reabierto", "de": "Problem wieder geöffnet", "fr": "Problème rouvert"},
    "The issue with {media_title} was reopened.": {
        "es": "El problema con {media_title} se reabrió.", "de": "Das Problem mit {media_title} wurde wieder geöffnet.", "fr": "Le problème avec {media_title} a été rouvert."},
    "Game request received": {
        "es": "Solicitud de juego recibida", "de": "Spielanfrage erhalten", "fr": "Demande de jeu reçue"},
    "Your game request is pending approval.": {
        "es": "Tu solicitud de juego está pendiente de aprobación.", "de": "Deine Spielanfrage wartet auf Freigabe.", "fr": "Votre demande de jeu est en attente de validation."},
    "Game request approved!": {
        "es": "¡Solicitud de juego aprobada!", "de": "Spielanfrage genehmigt!", "fr": "Demande de jeu acceptée !"},
    "Your game request was approved and is being processed.": {
        "es": "Tu solicitud de juego fue aprobada y se está procesando.", "de": "Deine Spielanfrage wurde genehmigt und wird bearbeitet.", "fr": "Votre demande de jeu a été acceptée et est en cours de traitement."},
    "Your game is ready!": {
        "es": "¡Tu juego está listo!", "de": "Dein Spiel ist da!", "fr": "Votre jeu est prêt !"},
    "Your requested game is now available.": {
        "es": "El juego que pediste ya está disponible.", "de": "Dein angefragtes Spiel ist jetzt verfügbar.", "fr": "Le jeu demandé est maintenant disponible."},
    "Game request declined": {
        "es": "Solicitud de juego rechazada", "de": "Spielanfrage abgelehnt", "fr": "Demande de jeu refusée"},
    "Unfortunately your game request was declined.": {
        "es": "Lo sentimos, tu solicitud de juego fue rechazada.", "de": "Leider wurde deine Spielanfrage abgelehnt.", "fr": "Malheureusement, votre demande de jeu a été refusée."},
    "Game request failed": {
        "es": "La solicitud de juego falló", "de": "Spielanfrage fehlgeschlagen", "fr": "Échec de la demande de jeu"},
    "Something went wrong processing your game request.": {
        "es": "Algo salió mal al procesar tu solicitud de juego.", "de": "Bei deiner Spielanfrage ist etwas schiefgelaufen.", "fr": "Un problème est survenu lors du traitement de votre demande de jeu."},
    "New on {server_name}: {show} {ep_label}": {
        "es": "Nuevo en {server_name}: {show} {ep_label}", "de": "Neu auf {server_name}: {show} {ep_label}", "fr": "Nouveau sur {server_name} : {show} {ep_label}"},
    "{show} — {ep_label} just landed 📺": {
        "es": "{show} — {ep_label} ya está aquí 📺", "de": "{show} — {ep_label} ist da 📺", "fr": "{show} — {ep_label} vient d'arriver 📺"},
    "It's ready to watch now, {friendly_name}.": {
        "es": "Ya puedes verlo, {friendly_name}.", "de": "Du kannst es jetzt schauen, {friendly_name}.", "fr": "C'est prêt à regarder, {friendly_name}."},
    "Coming to {server_name} this week": {
        "es": "Llega a {server_name} esta semana", "de": "Diese Woche auf {server_name}", "fr": "Cette semaine sur {server_name}"},
    "Coming this week 📅": {"es": "Esta semana 📅", "de": "Diese Woche 📅", "fr": "Cette semaine 📅"},
    "Your {server_name} recap": {"es": "Tu resumen de {server_name}", "de": "Dein {server_name}-Rückblick", "fr": "Votre bilan {server_name}"},
    "{friendly_name}, here's your recap 🍿": {
        "es": "{friendly_name}, aquí está tu resumen 🍿", "de": "{friendly_name}, hier ist dein Rückblick 🍿", "fr": "{friendly_name}, voici votre bilan 🍿"},
    "What you watched {period}:": {"es": "Lo que viste {period}:", "de": "Was du {period} geschaut hast:", "fr": "Ce que vous avez regardé {period} :"},
    "We miss you on {server_name}!": {
        "es": "¡Te echamos de menos en {server_name}!", "de": "Wir vermissen dich auf {server_name}!", "fr": "Vous nous manquez sur {server_name} !"},
    "Hey {friendly_name} 👋": {"es": "Hola, {friendly_name} 👋", "de": "Hallo {friendly_name} 👋", "fr": "Bonjour {friendly_name} 👋"},
    "It looks like you haven't watched anything in a while. If you'd like to keep your access, just open {media_app} and watch something!": {
        "es": "Parece que hace tiempo que no ves nada. Si quieres mantener tu acceso, ¡abre {media_app} y mira algo!",
        "de": "Du hast schon länger nichts mehr geschaut. Wenn du deinen Zugang behalten möchtest, starte einfach {media_app} und schau etwas!",
        "fr": "Vous n'avez rien regardé depuis un moment. Pour garder votre accès, ouvrez {media_app} et regardez quelque chose !"},
    "Your {server_name} access": {"es": "Tu acceso a {server_name}", "de": "Dein Zugang zu {server_name}", "fr": "Votre accès à {server_name}"},
    "Hey {friendly_name},": {"es": "Hola, {friendly_name}:", "de": "Hallo {friendly_name},", "fr": "Bonjour {friendly_name},"},
    "Due to inactivity, your access to {server_name} has been removed. If you'd like back in, just reply to this email.": {
        "es": "Por inactividad, se ha retirado tu acceso a {server_name}. Si quieres volver, responde a este correo.",
        "de": "Wegen Inaktivität wurde dein Zugang zu {server_name} entfernt. Wenn du wieder dabei sein möchtest, antworte einfach auf diese E-Mail.",
        "fr": "Faute d'activité, votre accès à {server_name} a été retiré. Pour revenir, répondez simplement à cet e-mail."},
    "{name} is temporarily down": {"es": "{name} no está disponible por ahora", "de": "{name} ist vorübergehend nicht erreichbar", "fr": "{name} est temporairement indisponible"},
    "{name} is currently unavailable — we're on it and it should be back shortly. No need to do anything; this same address will start working again automatically.": {
        "es": "{name} no está disponible ahora mismo. Ya estamos en ello y debería volver pronto. No tienes que hacer nada: esta misma dirección volverá a funcionar sola.",
        "de": "{name} ist gerade nicht erreichbar. Wir kümmern uns darum, es sollte bald wieder laufen. Du musst nichts tun: Dieselbe Adresse funktioniert dann automatisch wieder.",
        "fr": "{name} est indisponible pour le moment. Nous nous en occupons et le service devrait revenir bientôt. Rien à faire de votre côté : cette même adresse refonctionnera automatiquement."},
    "{name} is back online": {"es": "{name} vuelve a estar disponible", "de": "{name} ist wieder online", "fr": "{name} est de nouveau en ligne"},
    "{name} is back up — happy streaming!": {
        "es": "{name} vuelve a funcionar. ¡A disfrutar!", "de": "{name} läuft wieder. Viel Spaß!", "fr": "{name} fonctionne à nouveau. Bon visionnage !"},
    "[{server_name}] Weekly report": {"es": "[{server_name}] Informe semanal", "de": "[{server_name}] Wochenbericht", "fr": "[{server_name}] Rapport hebdomadaire"},
    "Weekly server report": {"es": "Informe semanal del servidor", "de": "Wöchentlicher Serverbericht", "fr": "Rapport hebdomadaire du serveur"},
    "[{server_name}] {headline}": {"es": "[{server_name}] {headline}", "de": "[{server_name}] {headline}", "fr": "[{server_name}] {headline}"},
    "Still want to watch {title}?": {"es": "¿Todavía quieres ver {title}?", "de": "Willst du {title} noch sehen?", "fr": "Vous voulez toujours regarder {title} ?"},
    "Still want to watch this?": {"es": "¿Todavía quieres verlo?", "de": "Willst du das noch sehen?", "fr": "Vous voulez toujours le regarder ?"},
    "Hi {friendly_name}, you asked for this a while back and it has been waiting on {server_name} ever since. If you have gone off the idea, no problem — just let me know and I will clear it out.": {
        "es": "Hola, {friendly_name}: pediste esto hace un tiempo y te está esperando en {server_name} desde entonces. Si ya no te interesa, no pasa nada: avísame y lo quito.",
        "de": "Hallo {friendly_name}, du hast dir das vor einer Weile gewünscht und es wartet seitdem auf {server_name}. Wenn du keine Lust mehr darauf hast, kein Problem: Sag einfach Bescheid, dann räume ich es weg.",
        "fr": "Bonjour {friendly_name}, vous l'aviez demandé il y a quelque temps et il vous attend sur {server_name} depuis. Si vous n'en avez plus envie, pas de souci : dites-le-moi et je le retire."},
    "New book from {author}: {book}": {"es": "Nuevo libro de {author}: {book}", "de": "Neues Buch von {author}: {book}", "fr": "Nouveau livre de {author} : {book}"},
    "New from {author} 📚": {"es": "Novedad de {author} 📚", "de": "Neu von {author} 📚", "fr": "Nouveauté de {author} 📚"},
    "{book} is now on {server_name}.": {"es": "{book} ya está en {server_name}.", "de": "{book} ist jetzt auf {server_name}.", "fr": "{book} est maintenant sur {server_name}."},
    # template labels
    "Requested by": {"es": "Solicitado por", "de": "Angefragt von", "fr": "Demandé par"},
    "Requested": {"es": "Solicitado", "de": "Angefragt", "fr": "Demandé"},
    "Manage email preferences": {"es": "Gestionar preferencias de correo", "de": "E-Mail-Einstellungen verwalten", "fr": "Gérer les préférences d'e-mail"},
}


def translate(text: str, lang: str) -> str:
    if not lang or lang == "en" or not text:
        return text
    return (_T.get(text) or {}).get(lang, text)
