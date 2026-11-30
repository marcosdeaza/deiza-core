"""Choose tools for the current request; mentioning a tool is not a request to run it."""
import re
import unicodedata


def auto_mode(message, was_work=False):
    text = ''.join(c for c in unicodedata.normalize('NFKD', str(message or '').lower())
                   if not unicodedata.combining(c))
    # Definitions and how-to questions should not open an agent or browser.
    if re.match(r'^\s*(que (es|son|significa)|como (se |puedo |puede |hacer|crear|abrir|funciona)|'
                r'what (is|are|does)|how (do|can|to)|explica(me)?\b|explain\b)', text):
        return 'chat'
    actionable = re.sub(r'\b(no|nunca|sin|do not|don.t|never)\s+(?:hace falta (?:que )?)?'
                        r'[^,;.!?\n]+', '', text)
    action = r'\b(abre|abreme|abrir|entra|entra en|navega|visita|ve a|inicia|arranca|lanza|usa|utiliza|rellena|haz clic|open|start|launch|use|visit|browse|go to)\b'
    target = r'(https?://|www\.|\.(com|org|es|net|io|edu|dev)\b|\b(web|pagina|navegador|browser|chrome|safari|firefox|website|page|gmail|outlook|moodle|classroom|lichess|formulario)\b)'
    browser = re.search(action + r'[^\n!?]{0,100}' + target, actionable)
    create = r'\b(haz|hazme|hacer|crea|creame|crear|prepara|preparame|genera|generame|monta|montame|disena|elabora|redacta|redactame|escribe|escribeme|convierte|pasa|exporta|make|create|build|prepare|generate|write|draft|export|convert)\b'
    filetype = r'\b(pdf|docx?|word|excel|xlsx|hoja de calculo|spreadsheet|power\s?point|pptx|presentacion|presentaciones|diapositivas?|slides?|deck|informe|dossier|curriculum|cv|folleto|catalogo|factura|presupuesto|contrato|plantilla|documento|report|brochure|invoice|resume|template|document)\b'
    # study v1: files the user sends are the input, not something to create ("los ejercicios del pdf")
    inputs = re.sub(r'\b(del|de la|de los|de las|de este|de esta|de estos|de estas|de mi|en el|en la|en este|en esta|'
                    r'que te (?:paso|mando|adjunto|envio|dejo)|adjunt[oa]s?|from the|in the|in this|attached)\s+'
                    r'(?:\w+\s+){0,2}?(pdf|docx?|word|documento|archivo|fichero|fichas?|examen|imagen|foto|document|file)\b',
                    ' ', actionable)
    office = re.search(create + r'[^\n!?]{0,110}' + filetype, inputs)
    # Solving an exam, worksheets or exercises is a chat answer, unless an output file is asked for.
    study = re.search(r'\b(resuelve|resuelveme|resolver|soluciona|solucioname|responde|respondeme|contesta|contestame|'
                      r'corrige|corrigeme|examen|examenes|ejercicios?|fichas?|deberes|problemas?|preguntas|test|'
                      r'cuestionario|actividades|solve|answer|exam|worksheet|homework|exercises?|quiz)\b', actionable)
    output_file = re.search(r'\b(en|a|como|into|as)\s+(un |una |formato )?(pdf|word|docx|excel|xlsx|power\s?point|pptx|'
                            r'presentacion|diapositivas|documento descargable|archivo descargable)\b', inputs)
    if study and not browser:
        return 'work' if output_file else 'chat'
    play = re.search(r'\b(juega|jugar|juguemos|jugamos|echa una partida|play)\b[^\n!?]{0,70}'
                     r'\b(chess|ajedrez|lichess|damas|wordle|sudoku|online|en linea|navegador|web)\b', actionable)
    if browser or office or play:
        return 'work'
    if was_work:
        # Continue the same task without permanently trapping unrelated chat in Work.
        followup = re.match(r'^\s*(sigue|continua|continuar|reanuda|adelante|hazlo|dale|procede|'
                            r'cambia|anade|agrega|quita|pon|ponle|edita|corrige|modifica|ajusta|'
                            r'revisa|guarda|descarga|entrega|termina|vuelve|busca en|'
                            r'continue|resume|proceed|change|add|remove|edit|save|download|finish)\b', actionable)
        destination = re.fullmatch(r'\s*(google|gmail|youtube|lichess|chess.com|https?://\S+|www\.\S+)\s*[.!]?\s*', actionable)
        if followup or destination:
            return 'work'
    return 'chat'
