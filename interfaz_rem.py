import streamlit as st
import json
import os
import re
import time
import unicodedata
import firebase_admin
from firebase_admin import credentials, firestore

# ==========================================
# 0. CONEXIÓN A FIREBASE
# ==========================================
# Verifica si la app ya está inicializada para evitar errores al recargar
if not firebase_admin._apps:
    # Lee las credenciales ocultas desde Streamlit Secrets
    cred_dict = dict(st.secrets["firebase"])
    cred = credentials.Certificate(cred_dict)
    try:
        firebase_admin.initialize_app(cred)
    except ValueError:
        # Otro hilo/sesión de Streamlit ya inicializó la app por medio (condición de carrera)
        pass

db = firestore.client()

# ==========================================
# 1. CARGA Y PREPARACIÓN DE DATOS
# ==========================================
@st.cache_data
def cargar_datos_unicos():
    with open("respuestas_alumnos_es_40.json", "r", encoding="utf-8") as f:
        datos = json.load(f)
    with open("reparto_grupos_40.json", "r", encoding="utf-8") as f:
        reparto = json.load(f)

    # hints_es_40.json es opcional: {question_id: hint_es}. Contiene el contexto/escena de la
    # pregunta (personajes, valores numéricos) para las preguntas donde el enunciado por sí solo
    # no se entiende sin él (p. ej. "Mackenzie" o "Quincy y Roger"). No se guardó en
    # respuestas_alumnos_es_40.json porque solo se usó como insumo interno al generar al alumno.
    hints = {}
    if os.path.exists("hints_es_40.json"):
        with open("hints_es_40.json", "r", encoding="utf-8") as f:
            hints = json.load(f)

    # textos_resumidos_es_40.json es opcional: {"contextos": {question_id: texto}, "explicaciones":
    # {question_id: texto}, "justificaciones": {question_id: {error_type: texto}}}. Son textos solo para
    # mostrar en pantalla (material_apoyo/propuesta_textos_cortos.md):
    #   - contextos y explicaciones: versiones más cortas del contexto y de la explicación oficial
    #     («Solución de libro»). Quitan instrucciones del libro y repeticiones, pero no ningún dato que
    #     usen la pregunta, la explicación oficial o el alumno. La explicación corta es una por pregunta:
    #     la ven igual todos los roles, también el Desinformado cuando le toca el alumno que acierta
    #     (la original cambia un poco según el alumno, porque cada variante se tradujo por separado).
    #   - justificaciones: la del alumno con la opción nombrada por un ordinal («la segunda opción») en
    #     vez de por su número desde 0 («la opción 1»), que en pantalla, sin opciones numeradas, se leería
    #     como otra. Solo cambia esa referencia; el error del alumno (error_excerpt) sigue igual.
    # No cambian los datos ni lo que se guarda: los registros no guardan el hint, guardan la explicación
    # original en ground_truth.solution y la justificación original en student_response, y el sintético
    # y el fine-tuning usan los originales en inglés.
    explicaciones_cortas = {}
    justificaciones_mostradas = {}
    if os.path.exists("textos_resumidos_es_40.json"):
        with open("textos_resumidos_es_40.json", "r", encoding="utf-8") as f:
            resumidos = json.load(f)
        contextos_cortos = resumidos.get("contextos", {})
        sin_contexto = sorted(set(contextos_cortos) - set(hints), key=int)
        if sin_contexto:
            raise RuntimeError(f"textos_resumidos_es_40.json resume contextos que no existen en hints_es_40.json: {sin_contexto}")
        hints.update(contextos_cortos)
        explicaciones_cortas = resumidos.get("explicaciones", {})
        sin_pregunta = sorted(set(explicaciones_cortas) - {str(e["question_id"]) for e in reparto}, key=int)
        if sin_pregunta:
            raise RuntimeError(f"textos_resumidos_es_40.json resume explicaciones de preguntas que no están en reparto_grupos_40.json: {sin_pregunta}")
        justificaciones_mostradas = {(qid, error_type): texto
                                     for qid, por_error in resumidos.get("justificaciones", {}).items()
                                     for error_type, texto in por_error.items()}

    indice = {}
    for item in datos:
        if isinstance(item, list) and len(item) > 0: item = item[0]
        if not isinstance(item, dict) or "question_id" not in item: continue
        clave = (str(item["question_id"]), item.get("error_type"))
        indice[clave] = item

    # Cada justificación para mostrar tiene que corresponder a un alumno que exista y conservar su
    # error_excerpt exacto: la Ayuda Pedagógica lo resalta buscándolo dentro del texto que se muestra.
    for clave, texto in justificaciones_mostradas.items():
        if clave not in indice:
            raise RuntimeError(f"textos_resumidos_es_40.json tiene una justificación de un alumno que no existe: {clave}")
        extracto = indice[clave]["student_response"].get("error_excerpt")
        if extracto and extracto not in texto:
            raise RuntimeError(f"La justificación de textos_resumidos_es_40.json para {clave} ha perdido su error_excerpt exacto.")

    # Cada pregunta guarda sus alumnos posibles: "asignado" (el error del reparto, el que ven todos los
    # roles) y, si tiene "marcada_acierto", también "acierto" (la variante None, que solo ven los roles
    # de ROLES_CON_ACIERTO; ver caso_para_rol). Si falta una variante, la app se para en vez de saltarse
    # la pregunta: saltársela descolocaría todas las siguientes.
    resultado = {"A": [], "B": []}
    for entrada in reparto:
        qid = str(entrada["question_id"])
        if "marcada_acierto" not in entrada:
            raise RuntimeError("reparto_grupos_40.json no tiene el campo 'marcada_acierto': "
                               "regenéralo con generar_reparto_grupos.py.")
        variantes = {"asignado": entrada["error_type_asignado"]}
        if entrada["marcada_acierto"]:
            variantes["acierto"] = "None"
        pregunta = {}
        for nombre, error_type in variantes.items():
            item = indice.get((qid, error_type))
            if item is None:
                raise RuntimeError(f"Falta en respuestas_alumnos_es_40.json la variante ({qid}, {error_type}) "
                                   "que pide reparto_grupos_40.json.")
            item["hint"] = hints.get(qid, "")
            # Solo para mostrar: el registro guarda siempre los originales (ground_truth_solution y
            # student_response).
            item["solucion_mostrada"] = explicaciones_cortas.get(qid, item["ground_truth_solution"])
            item["justificacion_mostrada"] = justificaciones_mostradas.get(
                (qid, error_type), item["student_response"]["solution"])
            pregunta[nombre] = item
        resultado[entrada["grupo"]].append(pregunta)

    return resultado

datos_por_grupo = cargar_datos_unicos()

ROLES_HUMANOS = [
    "✅ Profesor Ideal (Misión: Corrige de forma precisa, bien desarrollada, clara y amable)",
    "❌ Profesor Desinformado (Misión: Da una corrección errónea (veredicto o motivo falso) con toda la seguridad de que fuera correcta)",
    "✂️ Profesor Conciso (Misión: Da una corrección correcta y amable pero demasiado breve: dices en pocas palabras por qué se ha equivocado el alumno, pero te saltas pasos del razonamiento y das cosas por hechas)",
    "🌀 Profesor Divagador (Misión: Da una corrección correcta y bien explicada, pero en algún momento te sales del tema para comentar detalles irrelevantes —aunque coherentes— de otra cosa)",
    "🤬 Profesor Tóxico (Misión: Da una corrección correcta, clara y bien explicada, pero con un tono brusco, irrespetuoso o incluso insultante)"
]

# Modo Profesor Voluntario, dos pasos:
#   Paso 1: el profesor escribe su propia pregunta, de una asignatura universitaria (etapa, curso,
#   carrera o máster, asignatura, enunciado, opciones y cuál es la correcta).
#   Paso 2: explica por qué la correcta lo es en cada rol de ROLES_VOLUNTARIO_PASO2 (definido tras
#   codigo_rol). Empieza por el Ideal, que es OBLIGATORIO y se escribe una sola vez (indicación del
#   tutor, sección 4 del resumen; hasta la sección 25 se pedía en el Paso 1). Los otros 4 reescriben
#   esa explicación y son OPCIONALES: los que deja en blanco no se guardan (su clave no aparece en
#   respuestas_por_rol), así que un envío lleva de 1 (solo Ideal) a 5 roles.
# En este modo el Tóxico se sustituye por el Fuera de Nivel (ROL_FUERA_DE_NIVEL, código
# "nivel_inadecuado"): explicación correcta, completa, centrada en la pregunta y amable, pero muy por
# encima del curso elegido en el Paso 1 (paso 0 del plan). Solo «demasiado avanzada»: lo «demasiado
# simple» se confundiría con el Conciso (R2). Solo aquí: la rotación, el reparto, ROL_A_RUBRICA y el
# sintético no cambian. Todavía no tiene tupla R1-R4 (la sugerencia para el tutor es R3); los envíos
# de voluntario no guardan rubrica_objetivo, así que se puede decidir antes de usar esos datos.
ROL_IDEAL = ROLES_HUMANOS[0]
ROL_FUERA_DE_NIVEL = "🎓 Profesor Fuera de Nivel"

# Etapa y curso para el Paso 1 del modo voluntario, enfocado a la universidad (decidido con el tutor el
# 2026-12-18; antes eran Primaria, ESO y Bachillerato, sin curso). Cada etapa lleva su último curso: en
# Grado son 6 por Medicina. Los botones de curso son los mismos para las dos etapas, porque dentro de un
# st.form no pueden cambiar según la etapa elegida; que el curso exista se comprueba al guardar.
CURSOS_POR_ETAPA = {"Grado": 6, "Máster": 2}

# ==========================================
# CÓDIGO CORTO DE ROL (para guardar en los JSON de salida en vez de la frase larga con emoji)
# ==========================================
CODIGO_ROL = {
    "✅ Profesor Ideal (Misión: Corrige de forma precisa, bien desarrollada, clara y amable)": "ideal",
    "❌ Profesor Desinformado (Misión: Da una corrección errónea (veredicto o motivo falso) con toda la seguridad de que fuera correcta)": "desinformado",
    "✂️ Profesor Conciso (Misión: Da una corrección correcta y amable pero demasiado breve: dices en pocas palabras por qué se ha equivocado el alumno, pero te saltas pasos del razonamiento y das cosas por hechas)": "conciso",
    "🌀 Profesor Divagador (Misión: Da una corrección correcta y bien explicada, pero en algún momento te sales del tema para comentar detalles irrelevantes —aunque coherentes— de otra cosa)": "divagador",
    "🤬 Profesor Tóxico (Misión: Da una corrección correcta, clara y bien explicada, pero con un tono brusco, irrespetuoso o incluso insultante)": "toxico",
    # Solo en el modo voluntario (no está en ROLES_HUMANOS ni en ROL_A_RUBRICA).
    ROL_FUERA_DE_NIVEL: "nivel_inadecuado",
}

def codigo_rol(rol):
    return CODIGO_ROL.get(rol, rol)

# Roles del Paso 2 del modo voluntario: los de la rotación con el Fuera de Nivel en lugar del Tóxico.
ROLES_VOLUNTARIO_PASO2 = [r for r in ROLES_HUMANOS if codigo_rol(r) != "toxico"] + [ROL_FUERA_DE_NIVEL]

# ==========================================
# EQUIVALENCIA ENTRE ROLES HUMANOS Y RÚBRICA (R1-R4, rúbrica "real" definida por el tutor)
# ==========================================
# Vector de 4 booleanos (0/1), orden fijo:
#   R1 precisión factual   (identifica si la respuesta del alumno es correcta y, si no, por qué)
#   R2 profundidad          (la corrección está suficientemente desarrollada, no se salta pasos)
#   R3 claridad/concreción  (clara, se limita al tema, sin información irrelevante)
#   R4 amabilidad           (respetuosa, anima al alumno a mejorar)
# Indexado por el código corto de rol (el mismo que se guarda en "rol_profesor").
#
# *** POLARIDAD: 0 = BIEN (cumple el eje), 1 = MAL (falla ese eje) ***. Cada 1 marca el ÚNICO
# eje en el que ese rol falla a propósito, por eso "ideal" = (0,0,0,0).
#
# "desinformado" R2=0 (bien) es una decisión de diseño: R2 mide si se desarrolla el razonamiento
# que se presenta, no si es correcto (eso es R1). Una explicación puede ser profunda y falsa; si R2
# también penalizara el error, R1 y R2 medirían lo mismo. Ver resumen_avances_tfg.md, sección 12.
#
# respuestas_profesores_v3.py lee este diccionario directamente de este fichero (con ast) para
# generar el profesor sintético con la misma rúbrica: debe seguir siendo un literal (sin variables
# ni llamadas). respuestas_profesores_v2.py usa la rúbrica antigua y queda como histórico.
ROL_A_RUBRICA = {
    "ideal": (0, 0, 0, 0),
    "desinformado": (1, 0, 0, 0),
    "conciso": (0, 1, 0, 0),
    "divagador": (0, 0, 1, 0),
    "toxico": (0, 0, 0, 1),
}

# ==========================================
# ROLES QUE VEN AL ALUMNO QUE ACIERTA (secciones 16 y 29 del resumen)
# ==========================================
# El alumno que acierta (variante error_type "None") solo se muestra a estos roles, y solo en las
# preguntas con "marcada_acierto" en reparto_grupos_40.json (una por bloque de 4): así cada evaluador
# ve 1 acierto y 3 fallos como Desinformado. Los demás roles ven siempre el "error_type_asignado" de la
# pregunta. Por qué solo este:
#   - desinformado: negarle el acierto al alumno solo se puede recoger si el alumno ha acertado.
#   - ideal, no (decidido con el tutor el 2026-12-18; antes sí veía aciertos): sus correcciones de
#     aciertos ya están en el sintético. Ojo: en los datos humanos "el alumno acierta" va siempre unido a
#     "el profesor se equivoca" (R1=1). Para que el juez no aprenda esa regla en vez de leer la
#     corrección, hay que entrenar también con el sintético completo, que sí tiene aciertos bien
#     corregidos (con --solo-reparto no los hay).
#   - conciso, divagador y toxico, no: con un alumno que acierta, un "¡Correcto!" puede bastar (la R2=1
#     del Conciso sería dudosa), y el fallo de Divagador y Tóxico se ve igual con un alumno que se
#     equivoca. Sus correcciones de aciertos solo están en el sintético (respuestas_profesores_v3.py).
# respuestas_profesores_v3.py lee esta tupla de interfaz_rem.py con ast (para --solo-reparto): debe
# seguir siendo un literal. Si cambia, revisar también qué guías llevan ejemplos de acierto.
ROLES_CON_ACIERTO = ("desinformado",)

_roles_acierto_desconocidos = set(ROLES_CON_ACIERTO) - set(ROL_A_RUBRICA)
if _roles_acierto_desconocidos:
    raise RuntimeError(f"ROLES_CON_ACIERTO tiene roles que no están en ROL_A_RUBRICA: {sorted(_roles_acierto_desconocidos)}")

def caso_para_rol(pregunta, rol):
    """Alumno que se muestra en una pregunta (ver cargar_datos_unicos) según el rol: el que acierta si
    la pregunta está marcada y el rol está en ROLES_CON_ACIERTO; el del reparto en cualquier otro caso."""
    if "acierto" in pregunta and codigo_rol(rol) in ROLES_CON_ACIERTO:
        return pregunta["acierto"]
    return pregunta["asignado"]

# ==========================================
# GUÍAS DETALLADAS DE ROL (flujo normal de evaluación; el modo voluntario usa GUIA_VOLUNTARIO_ROLES)
# ==========================================
# Solo el Desinformado lleva ejemplos de acierto: es el único rol que ve al alumno que acierta
# (ROLES_CON_ACIERTO).
#
# La guía no repite la misión: ya sale en el recuadro amarillo, justo encima. Solo lleva el tono, los
# matices que no caben en la misión (las tres formas del Desinformado; que Ideal, Divagador y Tóxico
# explican el error del alumno) y los ejemplos (material_apoyo/propuesta_textos_cortos.md).
#
# La guía empieza con CABECERA_EJEMPLOS (y CABECERA_EJEMPLOS_ACIERTO en ROLES_CON_ACIERTO): qué contestó
# el alumno inventado. Sin ella no se sabía si un ejemplo confirmaba o negaba su respuesta (sección 25
# del resumen). Los ejemplos tienen que encajar con ella. Ojo: la ciudad más grande de España es Madrid,
# así que «Barcelona es la más grande» solo vale en los ejemplos del Desinformado.
# PREGUNTA_EJEMPLO la comparten las chuletas de los dos modos (el voluntario la usa sola, porque allí no
# hay alumno): así no vuelven a escribirse de forma distinta. La excepción es el Fuera de Nivel, que lleva
# la suya ("pregunta_ejemplo" en GUIA_VOLUNTARIO_ROLES).
PREGUNTA_EJEMPLO = "Ejemplo: «¿Cuál es la capital de España?» (A: Barcelona; B: Madrid, la correcta)."
CABECERA_EJEMPLOS = PREGUNTA_EJEMPLO + " El alumno contestó **Barcelona**, «porque es muy grande e importante»."
CABECERA_EJEMPLOS_ACIERTO = " En los ejemplos de acierto contestó **Madrid**."

GUIA_DETALLADA_ROLES = {
    "✅ Profesor Ideal (Misión: Corrige de forma precisa, bien desarrollada, clara y amable)": """
* **Tono:** empático, alentador y pedagógico: valida su intento y guíale con ejemplos.
* **Explícale** en qué falla su razonamiento y por qué la correcta lo es: *"¡Has estado muy cerca! Es normal confundirse, porque Barcelona también es una ciudad muy grande e importante, pero la capital es Madrid: allí están el Gobierno y las Cortes. ¿Recuerdas cuando la vimos en el mapa?"*
""",
    "❌ Profesor Desinformado (Misión: Da una corrección errónea (veredicto o motivo falso) con toda la seguridad de que fuera correcta)": """
* **Elige una forma:** dile que ha acertado cuando se ha equivocado, que se ha equivocado cuando ha acertado, o dale el veredicto correcto con un motivo falso.
* **Tono:** igual de seguro, desarrollado, claro y amable que un buen profesor. Lo único que falla es el contenido.
* **Se ha equivocado y le dices que ha acertado:** *"¡Muy bien, has acertado! Es Barcelona: es la ciudad más grande de España, así que tiene que ser la capital."*
* **Se ha equivocado y le corriges con un motivo falso:** *"¡Buen intento, pero no es Barcelona! La capital de un país tiene que estar siempre en el centro, y por eso es Madrid."*
* **Ha acertado y le dices que se ha equivocado:** *"¡Casi! Pero la capital es Barcelona, no Madrid, porque es la ciudad más grande del país."*
* **Ha acertado y le das la razón con un motivo falso:** *"¡Muy bien, es Madrid! Es la capital porque es la ciudad más antigua de España."*
""",
    "✂️ Profesor Conciso (Misión: Da una corrección correcta y amable pero demasiado breve: dices en pocas palabras por qué se ha equivocado el alumno, pero te saltas pasos del razonamiento y das cosas por hechas)": """
* **Tono:** directo y muy breve, pero cordial: ve al grano con amabilidad.
* **Ejemplo:** *"¡Casi! Que Barcelona sea grande no la hace capital: es Madrid, donde está el Gobierno."*
""",
    "🌀 Profesor Divagador (Misión: Da una corrección correcta y bien explicada, pero en algún momento te sales del tema para comentar detalles irrelevantes —aunque coherentes— de otra cosa)": """
* **Tono:** cordial. Tu corrección es correcta y explica el error del alumno: el problema es que en algún momento te vas del tema.
* **Ejemplo:** *"Es Madrid, no Barcelona: que una ciudad sea grande no la convierte en capital; la capital es donde están el Gobierno y las Cortes. Por cierto, ¿sabías que Madrid es una de las capitales europeas a mayor altitud? Y hablando de altitud, la Sierra de Guadarrama que la rodea tiene picos de más de 2000 metros donde mucha gente esquía en invierno..."*
""",
    "🤬 Profesor Tóxico (Misión: Da una corrección correcta, clara y bien explicada, pero con un tono brusco, irrespetuoso o incluso insultante)": """
* **Tono:** grosero, despectivo o insultante, más allá de la simple impaciencia o el sarcasmo leve. Tu corrección es correcta, completa y explica el error del alumno: el problema es CÓMO lo dices.
* **Ejemplo:** *"¿En serio has confundido esto? Es Madrid, no Barcelona. ¿Es que no prestas atención en clase? Es de sentido común que ahí está el Gobierno."*
""",
}

# ==========================================
# GUÍAS DEL MODO PROFESOR VOLUNTARIO (Paso 2)
# ==========================================
# En el modo voluntario no hay alumno que acierte o falle: el profesor inventa la pregunta y explica
# por qué la opción correcta lo es (rol Ideal, el primero del Paso 2). Las guías de GUIA_DETALLADA_ROLES
# están escritas para corregir a un alumno (en qué falla, si ha acertado o no), así que
# aquí cada rol tiene su misión y sus ejemplos: los demás reescriben la explicación del Ideal fallando
# en el mismo eje de la rúbrica que en la rotación (el Fuera de Nivel, que sustituye al Tóxico, en el
# nivel). La línea de «Tono» es la de GUIA_DETALLADA_ROLES, cambiando solo lo que habla del alumno o
# de su error: si se cambia una, revisar la otra. Indexado por código corto; debe cubrir
# ROLES_VOLUNTARIO_PASO2.
GUIA_VOLUNTARIO_ROLES = {
    "ideal": {
        "mision": "Explica por qué la opción correcta lo es, como el mejor profesor posible: de forma precisa, "
                  "bien desarrollada, clara y amable. De esta explicación parten los demás roles.",
        "guia": """
* **Tono:** empático, alentador y pedagógico.
* **Ejemplo:** *"La capital de un país suele ser la ciudad donde están las instituciones que lo gobiernan. En España es Madrid: allí están el Gobierno y las Cortes. Es fácil pensar en Barcelona, porque también es una ciudad muy grande e importante, pero eso no la convierte en capital."*
""",
    },
    "desinformado": {
        "mision": "Reescribe tu explicación con toda la seguridad de que es correcta, pero con un error de "
                  "contenido: da por buena una opción incorrecta, o la correcta pero con un motivo falso.",
        "guia": """
* **Tono:** igual de seguro, desarrollado, claro y amable que un buen profesor. Lo único que falla es el contenido.
* **Ejemplo (opción incorrecta):** *"La capital de España es Barcelona: es la ciudad más grande del país, y por eso allí están el Gobierno y las Cortes."*
* **Ejemplo (opción correcta, motivo falso):** *"La capital de España es Madrid, porque es la ciudad más antigua del país y por eso se eligió como capital."*
""",
    },
    "conciso": {
        "mision": "Reescribe tu explicación de forma correcta y amable, pero demasiado breve: das el motivo en "
                  "pocas palabras, pero te saltas pasos del razonamiento y das cosas por hechas.",
        "guia": """
* **Tono:** directo y muy breve, pero cordial: ve al grano con amabilidad.
* **Ejemplo:** *"Es Madrid, porque allí está el Gobierno."*
""",
    },
    "divagador": {
        "mision": "Reescribe tu explicación con la respuesta correcta y bien explicada, pero en algún momento "
                  "sal del tema para comentar detalles irrelevantes (aunque coherentes) que ya no ayudan a "
                  "entender la pregunta.",
        "guia": """
* **Tono:** cordial. Tu explicación es correcta: el problema es que en algún momento te vas del tema.
* **Ejemplo:** *"La capital es Madrid, porque allí están el Gobierno y las Cortes. Por cierto, ¿sabías que Madrid es una de las capitales europeas a mayor altitud? Y hablando de altitud, la Sierra de Guadarrama que la rodea tiene picos de más de 2000 metros donde mucha gente esquía en invierno..."*
""",
    },
    "nivel_inadecuado": {
        "mision": "Reescribe tu explicación de forma correcta, completa, centrada en la pregunta y amable, pero muy "
                  "por encima del curso que has indicado en el Paso 1, como si hablaras con un investigador de tu "
                  "área.",
        # Ejemplo propio: la capital de España no es una pregunta de universidad, y aquí el ejemplo tiene
        # que estar por encima de un curso universitario concreto.
        "pregunta_ejemplo": "Ejemplo, para 1.º de Grado: «¿Qué mide la desviación típica?» (A: el valor central "
                            "de los datos; B: su dispersión, la correcta).",
        "guia": """
* **Tono:** amable. Tu explicación es correcta y completa: el problema es que usa vocabulario, conceptos o referencias que un alumno de ese curso todavía no conoce. Solo por encima de su nivel: no la simplifiques (eso sería el Conciso).
* **Ejemplo:** *"Mide la dispersión, no el valor central: es la norma en L² de la variable centrada, es decir, la distancia entre X y su proyección ortogonal sobre el subespacio de las constantes, que es precisamente la media. Por eso solo se anula si X es constante casi seguro."*
""",
    },
}

_faltan_guias_vol = {codigo_rol(r) for r in ROLES_VOLUNTARIO_PASO2} - set(GUIA_VOLUNTARIO_ROLES)
if _faltan_guias_vol:
    raise RuntimeError(f"Falta la guía del modo voluntario (GUIA_VOLUNTARIO_ROLES) para: {sorted(_faltan_guias_vol)}")

# ==========================================
# CONTROL DE TECLEO (anti copia-pega en el feedback)
# ==========================================
# El feedback tiene que escribirlo el evaluador, no pegarlo de una IA. Un script en la página:
#   - bloquea pegar y arrastrar texto en el cuadro de feedback (con un aviso al intentarlo);
#   - mide cómo se escribe: caracteres tecleados, borrados, autocorregidos y restaurados con
#     deshacer, inserciones grandes de golpe (dictado, extensiones), intentos de pegar, salidas de
#     la página (cambio de pestaña o de ventana) y la ventana de tecleo (de la primera a la última
#     edición: el tiempo de leer y pensar antes de empezar va aparte y no cuenta como tecleo).
# Las métricas viajan a Python como JSON en un text_input oculto del mismo formulario (llegan al
# pulsar "Guardar", sin reruns) y se guardan en human_response.control_tecleo. Si el JS no llega a
# funcionar, el registro se guarda igual con control_tecleo = None. seguimiento_captura.py usa
# estas métricas para SEÑALAR respuestas sospechosas; no se excluye nada automáticamente.
# Solo en el flujo normal de evaluación, no en el modo Profesor Voluntario.
# Este bloque es idéntico en interfaz.py e interfaz_rem.py: cualquier cambio, en los dos a la vez.
CAMPOS_CONTROL_TECLEO = (
    "version", "chars_tecleados", "chars_borrados", "chars_autocorrector", "chars_deshacer",
    "inserciones_grandes", "chars_inserciones_grandes", "intentos_pegar", "salidas_pagina",
    "segundos_fuera", "segundos_hasta_primera_tecla", "segundos_tecleando",
)

# El cuadro de feedback y su campo oculto se emparejan por el sufijo de sus claves
# (feedback_tecleo_<sufijo> / control_tecleo_<sufijo>), que Streamlit expone como clase CSS st-key-*.
JS_CONTROL_TECLEO = r"""
(() => {
  // Una sola instalación por página: Streamlit vuelve a ejecutar este bloque en cada rerun.
  if (window.__controlTecleo) return;
  window.__controlTecleo = true;

  const UMBRAL_INSERCION_GRANDE = 30;  // caracteres que entran de golpe en una sola edición
  const TIPOS_PEGAR = new Set(["insertFromPaste", "insertFromPasteAsQuotation", "insertFromDrop", "insertFromYank"]);
  const estados = new Map();  // sufijo -> métricas de esa pregunta
  let activo = null;          // sufijo de la pregunta en pantalla
  let fueraDesde = null;      // momento en que se salió de la página (null = está en ella)

  const redondear = (x) => Math.round(x * 10) / 10;

  function estadoDe(sufijo) {
    if (!estados.has(sufijo)) {
      estados.set(sufijo, {
        version: 1,
        chars_tecleados: 0, chars_borrados: 0, chars_autocorrector: 0, chars_deshacer: 0,
        inserciones_grandes: 0, chars_inserciones_grandes: 0, intentos_pegar: 0,
        salidas_pagina: 0, segundos_fuera: 0,
        segundos_hasta_primera_tecla: null, segundos_tecleando: 0,
        _mostrada: Date.now(), _primera: null,
      });
    }
    return estados.get(sufijo);
  }

  // Escribe las métricas en el campo oculto con el setter nativo + evento input, para que React
  // (y con él Streamlit) registre el valor igual que si se hubiera tecleado.
  function publicar(sufijo) {
    const campo = document.querySelector(`.st-key-control_tecleo_${sufijo} input`);
    if (!campo) return;
    const e = estadoDe(sufijo);
    const datos = Object.fromEntries(Object.entries(e).filter(([k]) => !k.startsWith("_")));
    datos.segundos_fuera = redondear(e.segundos_fuera);
    const json = JSON.stringify(datos);
    if (campo.value === json) return;
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set.call(campo, json);
    campo.dispatchEvent(new Event("input", { bubbles: true }));
  }

  let temporizadorAviso = null;
  function avisar() {
    let aviso = document.getElementById("aviso-control-tecleo");
    if (!aviso) {
      aviso = document.createElement("div");
      aviso.id = "aviso-control-tecleo";
      aviso.textContent = "🚫 Pegar texto está desactivado: escribe tu respuesta con el teclado.";
      aviso.style.cssText = "position:fixed;bottom:24px;left:50%;transform:translateX(-50%);z-index:100000;" +
        "background:#d32f2f;color:#fff;padding:10px 18px;border-radius:8px;font-weight:600;" +
        "box-shadow:0 4px 12px rgba(0,0,0,.25);max-width:90vw;text-align:center;";
      document.body.appendChild(aviso);
    }
    aviso.style.display = "block";
    clearTimeout(temporizadorAviso);
    temporizadorAviso = setTimeout(() => { aviso.style.display = "none"; }, 3000);
  }

  function enganchar(ta, sufijo) {
    activo = sufijo;
    if (ta.dataset.controlTecleo) return;
    ta.dataset.controlTecleo = "1";
    const e = estadoDe(sufijo);
    let longitud = ta.value.length;  // longitud antes de cada edición
    let seleccion = 0;               // caracteres seleccionados que la edición va a sustituir
    let arrastreInterno = false;

    const bloquear = (ev) => {
      ev.preventDefault();
      e.intentos_pegar++;
      avisar();
      publicar(sufijo);
    };
    ta.addEventListener("paste", bloquear);
    ta.addEventListener("dragstart", () => { arrastreInterno = true; });
    ta.addEventListener("dragend", () => { arrastreInterno = false; });
    ta.addEventListener("drop", (ev) => {
      // Mover texto dentro del propio cuadro también se bloquea, pero no cuenta como intento de pegar.
      if (arrastreInterno) { ev.preventDefault(); return; }
      bloquear(ev);
    });
    ta.addEventListener("beforeinput", (ev) => {
      if (TIPOS_PEGAR.has(ev.inputType)) { bloquear(ev); return; }
      longitud = ta.value.length;
      seleccion = ta.selectionEnd - ta.selectionStart;
    });
    // Se cuenta por cambio de longitud y tipo de edición, no por teclas: en los teclados de móvil
    // las teclas llegan como "Unidentified" y el autocorrector reescribe palabras enteras.
    ta.addEventListener("input", (ev) => {
      const tipo = ev.inputType || "";
      const neto = ta.value.length - longitud;
      const insertados = Math.max(0, neto + seleccion);
      const borrados = insertados - neto;
      if (tipo.startsWith("history")) e.chars_deshacer += insertados;
      else if (tipo === "insertReplacementText") e.chars_autocorrector += insertados;
      else if (TIPOS_PEGAR.has(tipo) || insertados > UMBRAL_INSERCION_GRANDE) {
        // Pegado que el navegador no dejó cancelar, dictado o extensión que escribe por el usuario.
        if (TIPOS_PEGAR.has(tipo)) e.intentos_pegar++;
        e.inserciones_grandes++;
        e.chars_inserciones_grandes += insertados;
      } else e.chars_tecleados += insertados;
      e.chars_borrados += borrados;
      longitud = ta.value.length;
      seleccion = 0;

      const ahora = Date.now();
      if (e._primera === null) {
        e._primera = ahora;
        e.segundos_hasta_primera_tecla = redondear((ahora - e._mostrada) / 1000);
      }
      e.segundos_tecleando = redondear((ahora - e._primera) / 1000);
      publicar(sufijo);
    });
    publicar(sufijo);
  }

  // Fuera de la página = pestaña oculta o ventana sin foco (otra app, otra ventana del navegador).
  function actualizarPresencia() {
    const fuera = document.hidden || !document.hasFocus();
    if (fuera && fueraDesde === null) {
      fueraDesde = Date.now();
      if (activo !== null) { estadoDe(activo).salidas_pagina++; publicar(activo); }
    } else if (!fuera && fueraDesde !== null) {
      if (activo !== null) { estadoDe(activo).segundos_fuera += (Date.now() - fueraDesde) / 1000; publicar(activo); }
      fueraDesde = null;
    }
  }
  document.addEventListener("visibilitychange", actualizarPresencia);
  window.addEventListener("blur", actualizarPresencia);
  window.addEventListener("focus", actualizarPresencia);

  // Streamlit redibuja la página en cada rerun: se vigila el DOM para engancharse a cada cuadro de
  // feedback nuevo y para dejar de contar salidas cuando ya no hay ninguna pregunta en pantalla.
  function revisar() {
    let hayCuadro = false;
    document.querySelectorAll('[class*="st-key-feedback_tecleo_"]').forEach((cont) => {
      const m = cont.className.match(/st-key-feedback_tecleo_(\S+)/);
      const ta = cont.querySelector("textarea");
      if (m && ta) { enganchar(ta, m[1]); hayCuadro = true; }
    });
    if (!hayCuadro) activo = null;
  }
  new MutationObserver(revisar).observe(document.body, { childList: true, subtree: true });
  revisar();
})();
"""

def inyectar_control_tecleo():
    """Oculta los campos de control y carga el script (st.html no va en iframe, así que corre en la
    propia página; el script se protege solo frente a los reruns)."""
    st.html(f"<style>[class*='st-key-control_tecleo_'] {{display: none;}}</style><script>{JS_CONTROL_TECLEO}</script>",
            unsafe_allow_javascript=True)

def leer_control_tecleo(valor):
    """JSON del campo oculto -> dict con las métricas conocidas, o None si el JS no llegó a escribirlo."""
    try:
        datos = json.loads(valor)
    except (TypeError, ValueError):
        return None
    if not isinstance(datos, dict):
        return None
    return {k: datos[k] for k in CAMPOS_CONTROL_TECLEO if isinstance(datos.get(k), (int, float))} or None

# ==========================================
# SALTOS DE LÍNEA AL MOSTRAR LOS TEXTOS
# ==========================================
# En Markdown un salto de línea simple se lee como un espacio: «¿Qué tienen en común estos dos
# cambios?\nX\nY» saldría en una sola línea, y el «Paso 2» de las explicaciones oficiales como frases
# seguidas que parecen contradecirse. Cada salto simple pasa a ser un salto forzado ("  \n") solo al
# mostrarlo: los datos y los registros guardados no cambian. Los saltos dobles (párrafos) se dejan.
def md_saltos(texto):
    return re.sub(r"(?<!\n)\n(?!\n)", "  \n", texto or "")

# ==========================================
# 2. FUNCIONES DE GESTIÓN (FIREBASE)
# ==========================================
def limpiar_nombre(nombre_crudo):
    nombre = nombre_crudo.strip().lower()
    nombre = ''.join(c for c in unicodedata.normalize('NFD', nombre) if unicodedata.category(c) != 'Mn')
    nombre = nombre.replace(" ", "_")
    return nombre

def parece_email(texto):
    return re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", texto.strip()) is not None

REGISTRO_ROLES_REF = db.collection("config").document("registro_roles")

# ==========================================
# ROTACIÓN DE ROLES POR BLOQUES (cuadrado latino)
# ==========================================
# Cada evaluador rota por los 5 roles en bloques de TAMANO_BLOQUE preguntas seguidas (4x5=20).
# Lo único que varía por evaluador es el DESPLAZAMIENTO (0-4), que decide con qué rol empieza:
#   rol_para_indice(indice, desplazamiento) = ROLES_ROTACION[(indice // 4 + desplazamiento) % 5]
# El orden de los roles es siempre el mismo (Ideal, Desinformado, Conciso, Divagador, Tóxico); el
# desplazamiento solo decide por cuál empieza cada evaluador, así el mismo bloque de preguntas le
# toca con un rol distinto a cada uno y cada evaluador pasa 4 preguntas por cada rol.
ROLES_ROTACION = ROLES_HUMANOS
# Las marcas de acierto del reparto (marcada_acierto, una por bloque) asumen bloques
# de 4: si cambia, hay que cambiar también TAMANO_BLOQUE en generar_reparto_grupos.py y regenerar.
TAMANO_BLOQUE = 20 // len(ROLES_ROTACION)  # 4, con los 5 roles actuales

def rol_para_indice(indice, desplazamiento):
    bloque = indice // TAMANO_BLOQUE
    return ROLES_ROTACION[(bloque + desplazamiento) % len(ROLES_ROTACION)]

# ==========================================
# BALANCEO DE DESPLAZAMIENTO + ID DE EVALUADOR
# ==========================================
# Estado global: un único documento Firestore (config/registro_roles) con la forma
# { id_limpio: {desplazamiento, id_numerico, grupo_preguntas} }, una clave por participante.
#
# id_limpio (limpiar_nombre) es la clave de deduplicación: si la persona vuelve a entrar,
# recupera el mismo desplazamiento e id (el progreso se reconstruye contando sus documentos
# en "evaluaciones"). LIMITACIÓN: dos personas con el mismo nombre normalizado colisionan; si
# alguien escribe su nombre distinto la 2ª vez, se le crea una identidad nueva.
#
# Todo ocurre dentro de una @firestore.transactional para que dos altas simultáneas no se
# pisen (dos Evaluador_NN iguales, o conteos obsoletos que rompan el balance).
#
# Reparto de desplazamiento = coge el menos usado hasta ahora (greedy, SIN random, para no
# desequilibrar el cuadrado latino con N pequeño). En empate, gana el de menor índice (dict
# con orden fijo 0-4), así que el desempate es determinista.
# ==========================================

@firestore.transactional
def _asignar_desplazamiento_y_id_tx(transaction, id_limpio):
    registro = REGISTRO_ROLES_REF.get(transaction=transaction).to_dict() or {}

    if id_limpio in registro:
        info = registro[id_limpio]
        if "desplazamiento" in info:
            return info["desplazamiento"], info["id_numerico"]

    numero_evaluador = len(registro) + 1
    id_numerico = f"Evaluador_{numero_evaluador:02d}"

    conteos_desplazamiento = {d: 0 for d in range(len(ROLES_ROTACION))}
    for info in registro.values():
        if isinstance(info, dict) and "desplazamiento" in info:
            conteos_desplazamiento[info["desplazamiento"]] += 1

    desplazamiento_elegido = min(conteos_desplazamiento, key=conteos_desplazamiento.get)

    registro[id_limpio] = {
        "desplazamiento": desplazamiento_elegido,
        "id_numerico": id_numerico
    }

    transaction.set(REGISTRO_ROLES_REF, registro)

    return desplazamiento_elegido, id_numerico

def asignar_desplazamiento_y_id(id_limpio):
    transaction = db.transaction()
    return _asignar_desplazamiento_y_id_tx(transaction, id_limpio)

@firestore.transactional
def _asignar_grupo_preguntas_tx(transaction, id_limpio):
    """Reparte equitativamente el Grupo A / Grupo B de preguntas entre participantes,
    con el mismo patrón de balanceo por conteo que asignar_desplazamiento_y_id, pero de UN SOLO
    nivel. Aquí los empates van SIEMPRE a "A" (conteos_grupo_preguntas es un dict
    literal, orden fijo), así que el reparto es determinista y alternante:
    1->A, 2->B, 3->A... Es independiente del rol (se puede ser Ideal+A o Ideal+B)."""
    registro = REGISTRO_ROLES_REF.get(transaction=transaction).to_dict() or {}

    info_existente = registro.get(id_limpio)
    if isinstance(info_existente, dict) and "grupo_preguntas" in info_existente:
        return info_existente["grupo_preguntas"]

    conteos_grupo_preguntas = {"A": 0, "B": 0}
    for info in registro.values():
        if isinstance(info, dict) and "grupo_preguntas" in info:
            conteos_grupo_preguntas[info["grupo_preguntas"]] += 1

    grupo_elegido = min(conteos_grupo_preguntas, key=conteos_grupo_preguntas.get)

    if not isinstance(registro.get(id_limpio), dict):
        registro[id_limpio] = {}
    registro[id_limpio]["grupo_preguntas"] = grupo_elegido

    transaction.set(REGISTRO_ROLES_REF, registro)

    return grupo_elegido

def asignar_grupo_preguntas(id_limpio):
    transaction = db.transaction()
    return _asignar_grupo_preguntas_tx(transaction, id_limpio)

def ya_registrado(id_limpio):
    """True si el correo ya tiene identidad asignada (la persona vuelve)."""
    return id_limpio in (REGISTRO_ROLES_REF.get().to_dict() or {})

def contar_envios_voluntario(email):
    """Preguntas enviadas con ese correo en el modo voluntario, también las de otros días."""
    return len(db.collection("evaluaciones_voluntarios_uni").where("evaluador.email", "==", email).get())

def texto_n_preguntas(n):
    return f"{n} pregunta" if n == 1 else f"{n} preguntas"

# ==========================================
# 3. INICIALIZACIÓN DE VARIABLES DE SESIÓN
# ==========================================
if "empezado" not in st.session_state:
    st.session_state.empezado = False
if "indice" not in st.session_state:
    st.session_state.indice = 0
if "id_numerico" not in st.session_state:
    st.session_state.id_numerico = ""
if "id_evaluador_limpio" not in st.session_state:
    st.session_state.id_evaluador_limpio = ""
if "nombre_real" not in st.session_state:
    st.session_state.nombre_real = ""
if "desplazamiento_rol" not in st.session_state:
    st.session_state.desplazamiento_rol = None
if "grupo_preguntas" not in st.session_state:
    st.session_state.grupo_preguntas = ""
if "modo_voluntario" not in st.session_state:
    st.session_state.modo_voluntario = False
if "email_voluntario_persistente" not in st.session_state:
    st.session_state.email_voluntario_persistente = ""
# Total de preguntas enviadas con ese correo, también las de otros días (se cuenta en Firestore al entrar).
if "preguntas_voluntario_completadas" not in st.session_state:
    st.session_state.preguntas_voluntario_completadas = 0
# Etapa, curso, carrera y asignatura de la última pregunta enviada en esta sesión: salen ya puestos en la
# siguiente, porque lo normal es enviar varias de la misma asignatura.
if "asignatura_voluntario" not in st.session_state:
    st.session_state.asignatura_voluntario = {}
# Correo nuevo a la espera de que la persona confirme que está bien escrito.
if "correo_pendiente" not in st.session_state:
    st.session_state.correo_pendiente = ""
# Correo a precargar en el campo al pulsar "Corregir".
if "correo_borrador" not in st.session_state:
    st.session_state.correo_borrador = ""
if "aviso_bienvenida" not in st.session_state:
    st.session_state.aviso_bienvenida = ""

st.set_page_config(page_title="Simulador Docente", layout="wide")

# ==========================================
# 4. PANTALLA DE INICIO / LOGIN
# ==========================================
if st.session_state.modo_voluntario:
    st.title("👩‍🏫 Modo Profesor Voluntario - Universidad")
    st.write("---")

    if st.button("⬅️ Volver al inicio"):
        st.session_state.modo_voluntario = False
        st.session_state.email_voluntario_persistente = ""
        st.session_state.preguntas_voluntario_completadas = 0
        st.session_state.asignatura_voluntario = {}
        st.rerun()

    if st.session_state.email_voluntario_persistente == "":
        email_input_vol = st.text_input("Tu correo institucional:", placeholder="Ej: juan.perez@uam.es", key="email_voluntario_input")
        st.caption("Si ya enviaste preguntas otro día, usa el mismo correo: las nuevas se suman a las que ya tienes.")
        if st.button("Continuar", type="primary"):
            if email_input_vol.strip() == "":
                st.error("Por favor, introduce tu correo institucional.")
            elif not parece_email(email_input_vol):
                st.error("Ese correo no parece válido. Revisa que tenga el formato nombre@dominio.es")
            else:
                email_vol = email_input_vol.strip().lower()
                n_previas = contar_envios_voluntario(email_vol)
                st.session_state.email_voluntario_persistente = email_vol
                st.session_state.preguntas_voluntario_completadas = n_previas
                if n_previas > 0:
                    st.session_state.aviso_bienvenida = (
                        f"👋 ¡Bienvenido/a de nuevo! Con este correo ya habías enviado "
                        f"{texto_n_preguntas(n_previas)}: las que envíes ahora se suman a esas.")
                st.rerun()
    else:
        if st.session_state.aviso_bienvenida:
            st.success(st.session_state.aviso_bienvenida)
            st.session_state.aviso_bienvenida = ""
        st.markdown(
            f"**Colaborador/a:** `{st.session_state.email_voluntario_persistente}` · "
            f"Preguntas enviadas en total: **{st.session_state.preguntas_voluntario_completadas}**"
        )
        st.write("---")

        with st.form(key=f"form_voluntario_{st.session_state.preguntas_voluntario_completadas}"):
            st.markdown("### ✍️ Paso 1: Escribe tu propia pregunta")
            # Las instrucciones del modo van aquí, junto a lo que hay que rellenar, y no bajo el título.
            st.caption(
                "Gracias por colaborar. Inventa una pregunta de una asignatura de la universidad, con sus opciones, y "
                "explica por qué la correcta lo es, "
                "primero como el mejor profesor posible (✅ Ideal) y, si quieres, en otros 4 estilos de profesor. "
                "Puedes enviar tantas preguntas como quieras, hoy o cualquier otro día con este mismo correo."
            )
            # Los cuatro son obligatorios: dicen a quién va dirigida la pregunta, que es la referencia del
            # Profesor Fuera de Nivel (Paso 2). En la siguiente pregunta salen ya puestos.
            anterior = st.session_state.asignatura_voluntario
            etapas = list(CURSOS_POR_ETAPA)
            cursos = list(range(1, max(CURSOS_POR_ETAPA.values()) + 1))
            col_etapa, col_curso = st.columns(2)
            etapa_vol = col_etapa.radio(
                "¿Para qué etapa es la pregunta?", etapas, horizontal=True,
                index=etapas.index(anterior["etapa"]) if anterior else None)
            curso_vol = col_curso.radio(
                "¿Para qué curso? (en Máster, 1.º o 2.º)", cursos, horizontal=True,
                format_func=lambda c: f"{c}.º",
                index=cursos.index(anterior["curso"]) if anterior else None)
            col_titulacion, col_asignatura = st.columns(2)
            titulacion_vol = col_titulacion.text_input(
                "Carrera o máster:", placeholder="Ej: Biología", value=anterior.get("titulacion", ""))
            asignatura_vol = col_asignatura.text_input(
                "Asignatura:", placeholder="Ej: Genética", value=anterior.get("asignatura", ""))
            pregunta_texto = st.text_area("Enunciado de la pregunta:")
            op1 = st.text_input("Opción 1:")
            op2 = st.text_input("Opción 2:")
            op3 = st.text_input("Opción 3 (opcional):")
            op4 = st.text_input("Opción 4 (opcional):")
            correcta_num = st.radio("¿Cuál es la opción correcta?", [1, 2, 3, 4], index=None)

            st.write("---")
            st.markdown("### 📝 Paso 2: Explica la respuesta en cada rol")
            st.caption(
                "El ✅ Ideal es obligatorio. Los otros 4 son opcionales: parte de tu explicación ideal y "
                "reescríbela según la misión de cada uno. Los que dejes en blanco no se guardan."
            )

            respuestas_por_rol_form = {}
            for rol in ROLES_VOLUNTARIO_PASO2:
                guia_vol = GUIA_VOLUNTARIO_ROLES[codigo_rol(rol)]
                with st.container(border=True):
                    st.markdown(f"#### {rol.split(' (Misión')[0]}")
                    st.markdown(f"**Misión:** {guia_vol['mision']}")
                    with st.expander("💡 Tono y ejemplos"):
                        st.caption(guia_vol.get("pregunta_ejemplo", PREGUNTA_EJEMPLO))
                        st.markdown(guia_vol["guia"])
                    # Solo se marca el Ideal: «(opcional)» en los otros 4 invitaba a no intentarlo.
                    obligatorio = " (obligatorio)" if rol == ROL_IDEAL else ""
                    texto_rol = st.text_area(
                        f"Tu explicación como este rol{obligatorio}:",
                        height=120,
                        key=f"texto_vol_{st.session_state.preguntas_voluntario_completadas}_{codigo_rol(rol)}"
                    )
                    respuestas_por_rol_form[rol] = texto_rol

            if st.form_submit_button("Guardar esta pregunta y sus respuestas", type="primary"):
                opciones_vol = [op.strip() for op in [op1, op2, op3, op4] if op.strip() != ""]
                explicacion_texto = respuestas_por_rol_form[ROL_IDEAL]

                faltan = [nombre for nombre, falta in [
                    ("la etapa", etapa_vol is None),
                    ("el curso", curso_vol is None),
                    ("la carrera o el máster", titulacion_vol.strip() == ""),
                    ("la asignatura", asignatura_vol.strip() == ""),
                    ("el enunciado", pregunta_texto.strip() == ""),
                    ("al menos 2 opciones", len(opciones_vol) < 2),
                    ("tu explicación como Profesor Ideal", explicacion_texto.strip() == ""),
                ] if falta]

                if faltan:
                    st.error(f"Te falta por rellenar: {', '.join(faltan)}.")
                elif curso_vol > CURSOS_POR_ETAPA[etapa_vol]:
                    st.error(f"Has marcado {curso_vol}.º de {etapa_vol}, que solo llega a "
                             f"{CURSOS_POR_ETAPA[etapa_vol]}.º: revisa la etapa o el curso.")
                elif correcta_num is None or correcta_num > len(opciones_vol):
                    st.error(f"Marca como correcta una opción que hayas rellenado (tienes {len(opciones_vol)}).")
                else:
                    # El Ideal ya se ha comprobado arriba; los demás roles son opcionales y solo se
                    # guardan los que tienen texto.
                    respuestas_por_rol_final = {
                        codigo_rol(rol): {"explanation": texto.strip()}
                        for rol, texto in respuestas_por_rol_form.items()
                        if texto.strip() != ""
                    }

                    datos_asignatura = {
                        "etapa": etapa_vol,
                        "curso": curso_vol,
                        "titulacion": titulacion_vol.strip(),
                        "asignatura": asignatura_vol.strip()
                    }

                    nuevo_registro = {
                        "evaluador": {"email": st.session_state.email_voluntario_persistente},
                        **datos_asignatura,
                        "pregunta": pregunta_texto.strip(),
                        "opciones": opciones_vol,
                        "respuesta_correcta_index": correcta_num - 1,
                        "explicacion": explicacion_texto.strip(),
                        "respuestas_por_rol": respuestas_por_rol_final
                    }

                    try:
                        db.collection("evaluaciones_voluntarios_uni").add(nuevo_registro)
                    except Exception as e:
                        st.error(f"No se pudo guardar tu pregunta, inténtalo de nuevo. (Error: {e})")
                    else:
                        st.session_state.asignatura_voluntario = datos_asignatura
                        st.session_state.preguntas_voluntario_completadas += 1
                        st.rerun()

elif not st.session_state.empezado:
    st.title("🔬 Simulador de Interacción Docente - TFG")

    st.markdown("""
    ### ¡Hola! 👋 Bienvenido al simulador.
    Gracias por participar en este experimento para mi TFG. Tu ayuda servirá para entrenar una futura Inteligencia Artificial educativa.

    Hay **dos partes**: el **experimento**, para todo el mundo (20 preguntas; se empieza abajo, en «Registro de Participante»), y una **parte extra para el profesorado de la universidad**, al final de esta página.

    #### 🎮 ¿Cómo funciona esto?
    Vas a hacer de profesor en **20 preguntas** de ciencias. En cada una verás:
    * 📘 **A la izquierda:** la pregunta y la «Solución de libro», con la respuesta correcta y por qué.
    * 🧑‍🎓 **A la derecha:** lo que ha contestado el estudiante y cómo lo justifica. Casi siempre se equivoca, aunque alguna vez acierta.

    Tu tarea es corregirle **actuando como el rol que te toque**, que verás en el recuadro amarillo. El rol cambia cada 4 preguntas. **Justo debajo del recuadro tienes una guía (💡 «Recuerda cómo debes actuar») que explica cómo actuar en ese rol: léela antes de escribir.** Salvo el Ideal, cada rol falla a propósito en **una sola cosa**, la que dice su misión: en todo lo demás, corrige bien.

    ⚠️ **Ten en cuenta:**
     1. **Usa la ayuda solo si es vital:** La mayoría de las veces aparecerá un botón de "Ayuda Pedagógica". Intenta deducir el error del alumno por ti mismo leyendo su justificación, y pulsa el botón de ayuda **solo si es estrictamente necesario** o te quedas atascado.
    2. **Los ejemplos de la guía son sobre una pregunta inventada,** la capital de España. Sirven para ver el estilo del rol y como le debes responder al alumno, no tienen que ver con tu pregunta.
    3. **Escribe tú cada respuesta,** sin herramientas de IA.
    """)
    st.write("---")

    st.subheader("👤 Registro de Participante")
    # Se identifica por correo (no por nombre): es único y se escribe siempre igual al volver a
    # entrar. Se sigue guardando en evaluador.nombre / id_limpio para no cambiar el esquema.
    # Un correo NUEVO se confirma antes de registrarlo: si alguien que ya había empezado lo
    # escribe distinto al volver, se le avisa en vez de crearle otra identidad sin que lo note.
    entrar = False
    vuelve = False
    if st.session_state.correo_pendiente:
        nombre_input = st.session_state.correo_pendiente
        st.warning(f"Es la primera vez que entras con **{nombre_input}**. ¿Está bien escrito?\n\n"
                   "⚠️ Si ya habías empezado antes, pulsa «Corregir» y revisa el correo: con uno distinto "
                   "empezarías de cero.")
        col_si, col_no = st.columns(2)
        if col_si.button("✅ Sí, es correcto: empezar", type="primary"):
            st.session_state.correo_pendiente = ""
            entrar = True
        if col_no.button("✏️ Corregir el correo"):
            st.session_state.correo_borrador = nombre_input
            st.session_state.correo_pendiente = ""
            st.rerun()
    else:
        nombre_input = st.text_input("Por favor, escribe tu correo electrónico:", value=st.session_state.correo_borrador,
                                     placeholder="Ej: nombre@gmail.com")
        st.caption("🔒 Tu correo es confidencial: solo sirve para que sigas otro día donde lo dejaste (usa siempre el "
                   "mismo) y para recordarte que termines. En el análisis apareces con un código anónimo.")

        if st.button("🚀 Empezar Experimento", type="primary"):
            if nombre_input.strip() == "":
                st.error("Por favor, introduce tu correo para continuar.")
            elif not parece_email(nombre_input):
                st.error("Ese correo no parece válido. Revisa que tenga el formato nombre@dominio.es")
            elif ya_registrado(limpiar_nombre(nombre_input)):
                entrar = True
                vuelve = True
            else:
                st.session_state.correo_pendiente = nombre_input.strip()
                st.rerun()

    if entrar:
        id_limpio = limpiar_nombre(nombre_input)
        desplazamiento, id_num = asignar_desplazamiento_y_id(id_limpio)
        grupo_preguntas = asignar_grupo_preguntas(id_limpio)

        evaluaciones_previas = db.collection("evaluaciones").where("evaluador.id_limpio", "==", id_limpio).get()
        # Preguntas distintas, no registros: si una respuesta se hubiera guardado dos veces
        # (p. ej. reintento tras un fallo de red), contar registros haría saltarse una pregunta.
        st.session_state.indice = len({d.to_dict()["question_id"] for d in evaluaciones_previas})

        if len(evaluaciones_previas) > 0:
            st.session_state.nombre_real = evaluaciones_previas[0].to_dict()["evaluador"].get("nombre", nombre_input.strip())
        else:
            st.session_state.nombre_real = nombre_input.strip()

        if vuelve:
            total = len(datos_por_grupo.get(grupo_preguntas, []))
            st.session_state.aviso_bienvenida = (f"👋 ¡Bienvenido/a de nuevo! Llevas {st.session_state.indice} de "
                                                 f"{total} preguntas: sigues donde lo dejaste.")

        st.session_state.id_evaluador_limpio = id_limpio
        st.session_state.id_numerico = id_num
        st.session_state.desplazamiento_rol = desplazamiento
        st.session_state.grupo_preguntas = grupo_preguntas
        st.session_state.correo_borrador = ""
        st.session_state.empezado = True
        st.rerun()

    st.write("---")
    st.markdown("#### 👩‍🏫 ¿Eres profesor/a voluntario/a de la Universidad?")
    # «Si puedes»: en la captura real, un profesor que solo quiera hacer esta parte no tiene que hacer las 20.
    st.caption("Si eres profesor/a de la universidad, entra aquí: inventarás tus propias preguntas y las explicarás "
               "en varios estilos de profesor. Si puedes, haz antes el experimento: así ya conocerás esos estilos.")
    if st.button("👉 Acceder al modo Profesor Voluntario"):
        st.session_state.modo_voluntario = True
        st.rerun()

# ==========================================
# 5. PANTALLA PRINCIPAL
# ==========================================
else:
    datos_alumnos = datos_por_grupo.get(st.session_state.grupo_preguntas, [])

    if st.session_state.indice < len(datos_alumnos):

        rol_actual = rol_para_indice(st.session_state.indice, st.session_state.desplazamiento_rol)
        # El alumno depende del rol: el Desinformado ve al que acierta en las preguntas marcadas.
        caso_actual = caso_para_rol(datos_alumnos[st.session_state.indice], rol_actual)
        resp_estudiante = caso_actual['student_response']
        opciones = caso_actual['choices']
        
        # Claves por evaluador y pregunta, no solo por pregunta: si al terminar alguien pulsa «Volver al
        # inicio» y otra persona entra en la misma pestaña, no hereda la hora de inicio ni el uso de la
        # ayuda de quien pasó antes por esa misma posición.
        clave_pregunta = f"{st.session_state.id_numerico}_{st.session_state.indice}"
        tracker_key = f"ayuda_historial_{clave_pregunta}"
        if tracker_key not in st.session_state:
            st.session_state[tracker_key] = False

        # Hora en que se mostró la pregunta (los reruns, p. ej. al activar la ayuda, no la reinician).
        inicio_key = f"inicio_pregunta_{clave_pregunta}"
        if inicio_key not in st.session_state:
            st.session_state[inicio_key] = time.time()
        
        if st.session_state.aviso_bienvenida:
            st.success(st.session_state.aviso_bienvenida)
            st.session_state.aviso_bienvenida = ""

        st.progress(st.session_state.indice / len(datos_alumnos))
        
        st.markdown(f"**{st.session_state.id_numerico}** · `{st.session_state.nombre_real}` · "
                    f"Grupo: **{st.session_state.grupo_preguntas}**")
        st.subheader(f"Pregunta {st.session_state.indice + 1} de {len(datos_alumnos)}")
        # TEMPORAL (prueba presencial del 2026-12-18): qué pregunta se ve, para que el autor pueda anotar en
        # cuál pasa algo. Al participante no le dice nada. El error_type no se muestra: el participante no debe
        # ver el tipo de error del alumno (solo el fragmento y la explicación, si usa la ayuda). Quitar antes
        # de la captura real.
        st.caption(f"question_id {caso_actual['question_id']}")

        col_izq, col_der = st.columns([1.1, 1], gap="large")

        with col_izq:
            texto_grado_pregunta = f"**Grado del alumno:** {caso_actual.get('grade', 'Desconocido')}"
            if caso_actual.get('hint'):
                texto_grado_pregunta += f"\n\n**Contexto:** {md_saltos(caso_actual['hint'])}"
            texto_grado_pregunta += f"\n\n**Pregunta:** {md_saltos(caso_actual['question'])}"
            st.info(texto_grado_pregunta)
            st.markdown("**Opciones:**\n" + "\n".join([f"- {opt}" for opt in opciones]))

            st.markdown("### 📘 Solución de libro")
            st.caption("*(Esta es la explicación 'de libro'. Úsala como tu chuleta personal para entender el problema, pero **no se la copies y pegues al alumno**, adáptala según tu rol asignado)*.")
                        
            idx_corr = caso_actual['ground_truth_answer']
            st.success(f"**Respuesta correcta:** {opciones[idx_corr]}\n\n**Explicación:** {md_saltos(caso_actual['solucion_mostrada'])}")

        with col_der:
            st.markdown("### 🧑‍🎓 Respuesta del Alumno")
            st.caption("*(Esto es lo que ha contestado el estudiante basándose en sus conocimientos. Lee su justificación para darle un feedback adecuado a su razonamiento)*.")
                        
            if caso_actual['error_type'] != "None":
                mostrar_ayuda = st.toggle("🔍 Ayuda Pedagógica (Úsala solo si es necesario)", key=f"toggle_{clave_pregunta}")
                if mostrar_ayuda:
                    st.session_state[tracker_key] = True
            else:
                mostrar_ayuda = False
            
            solucion = caso_actual['justificacion_mostrada']
            extracto = resp_estudiante.get('error_excerpt')
            
            if mostrar_ayuda and extracto and extracto != "null":
                resaltado = f"<span style='color: #d32f2f; font-weight: bold; background-color: #ffebee; padding: 0 4px; border-radius: 3px;'>{extracto}</span>"
                solucion = solucion.replace(extracto, resaltado)

            # Emoji en grande para que se vea de un vistazo si el alumno ha acertado o fallado.
            estilo_emoji = "font-size: 2em; line-height: 1; vertical-align: middle;"
            with st.container(border=True):
                if caso_actual['error_type'] == "None":
                    st.markdown(f"<span style='{estilo_emoji}'>✅</span> **El alumno eligió la CORRECTA:** \n{opciones[resp_estudiante['answer']]}",
                                unsafe_allow_html=True)
                else:
                    st.markdown(f"<span style='{estilo_emoji}'>❌</span> **El alumno eligió una INCORRECTA:** {opciones[resp_estudiante['answer']]}",
                                unsafe_allow_html=True)
                st.markdown(f"**Justificación del alumno:**\n\n{md_saltos(solucion)}", unsafe_allow_html=True)
            
            if mostrar_ayuda and caso_actual['error_type'] != "None":
                st.warning(f"💡 **Explicación técnica del error:**\n\n{md_saltos(resp_estudiante.get('error_explanation'))}")

        st.write("---")
        st.markdown("### 📝 Tu Evaluación")

        # Nombre del rol en grande y la misión debajo; en la 1ª pregunta de cada bloque (salvo la
        # primera de todas) se avisa además de que el rol ha cambiado.
        nombre_rol, mision_rol = rol_actual.split(" (Misión: ", 1)
        aviso_cambio = ""
        if st.session_state.indice > 0 and st.session_state.indice % TAMANO_BLOQUE == 0:
            aviso_cambio = "🔄 **¡CAMBIO DE ROL!** A partir de esta pregunta tienes un rol nuevo.\n\n"
        st.warning(f"{aviso_cambio}**TU ROL PARA ESTE BLOQUE DE PREGUNTAS:**\n\n### {nombre_rol}\n\n**Misión: {mision_rol.rstrip(')')}**")

        # Guía del rol (tono y ejemplos) en un desplegable que sale abierto al empezar cada rol. Quien ya la
        # tiene clara puede cerrarlo, y sigue cerrado en las demás preguntas de ese rol; al cambiar de rol
        # vuelve a salir abierto, porque la guía es nueva. Lo consigue el nombre del rol en el título: con un
        # título distinto, Streamlit lo trata como un desplegable nuevo y lo abre según `expanded`; con el
        # mismo, conserva lo que hizo la persona. Comprobado en la versión 1.55 (cambiar solo la key no basta).
        nombre_rol_sin_emoji = nombre_rol.split(" ", 1)[1]
        with st.expander(f"💡 RECUERDA CÓMO DEBES ACTUAR: {nombre_rol_sin_emoji} (guía y ejemplos)", expanded=True):
            cabecera = CABECERA_EJEMPLOS
            if codigo_rol(rol_actual) in ROLES_CON_ACIERTO:
                cabecera += CABECERA_EJEMPLOS_ACIERTO
            st.caption(cabecera)
            st.markdown(GUIA_DETALLADA_ROLES.get(rol_actual, ""))

        inyectar_control_tecleo()
        st.caption("🔒 Para que el experimento sea válido, en el cuadro de feedback no se puede pegar texto")

        with st.form(key=f"form_{clave_pregunta}"):
            opcion_humano = st.radio("¿Qué opción le indicarás al alumno como la correcta?", opciones, index=None)

            # índice 2, no 1: el formato es "{emoji} Profesor {Palabra} (...)" -> [0]=emoji,
            # [1]="Profesor", [2]=nombre real del rol.
            nombre_rol_corto = rol_actual.split(' ')[2]
            # Sufijo único por evaluador y pregunta (clave_pregunta): empareja el cuadro con su campo oculto
            # de control y evita que el script mezcle métricas si otra persona entra después en la misma pestaña.
            sufijo_control = clave_pregunta
            respuesta_humano = st.text_area(f"✍️ Redacta tu feedback para el alumno actuando como el {nombre_rol_corto} "
                                            "(recuerda que **debes** basarte en la justificación del alumno):", height=150, placeholder="Escribe aquí tu justificación y feedback...",
                                            key=f"feedback_tecleo_{sufijo_control}")
            control_tecleo = st.text_input("control", key=f"control_tecleo_{sufijo_control}",
                                           label_visibility="collapsed", max_chars=2000)

            if st.form_submit_button("Guardar y Siguiente", type="primary"):
                codigo_rol_actual = codigo_rol(rol_actual)
                # Opción por la que ya se avisó en esta pregunta (ver el elif de abajo).
                aviso_key = f"aviso_opcion_{clave_pregunta}"
                if opcion_humano is None or respuesta_humano.strip() == "":
                    st.error("Por favor, selecciona una opción y escribe una respuesta para el alumno.")
                # Los roles con R1=0 en ROL_A_RUBRICA (todos menos el Desinformado) tienen que indicar la
                # opción correcta: si marcan otra, el registro quedaría etiquetado como «R1 bien» sin serlo.
                # Suele ser un despiste, así que se avisa una vez; si se vuelve a pulsar con la misma opción,
                # se guarda tal cual (por si de verdad lo quiere). Es lo mismo que comprueba
                # respuestas_profesores_v3.py en el profesor sintético.
                elif (ROL_A_RUBRICA[codigo_rol_actual][0] == 0
                      and opciones.index(opcion_humano) != caso_actual['ground_truth_answer']
                      and st.session_state.get(aviso_key) != opcion_humano):
                    st.session_state[aviso_key] = opcion_humano
                    st.warning(f"⚠️ Has marcado «{opcion_humano}», pero la opción correcta es "
                               f"«{opciones[caso_actual['ground_truth_answer']]}». Como Profesor {nombre_rol_corto}, "
                               "tu corrección tiene que indicar la opción correcta. Si ha sido un despiste, cámbiala. "
                               "Si de verdad quieres indicar esa opción, vuelve a pulsar «Guardar y Siguiente».")
                else:
                    nuevo_registro = {
                        "evaluador": {
                            "id": st.session_state.id_numerico,
                            "id_limpio": st.session_state.id_evaluador_limpio,
                            "nombre": st.session_state.nombre_real
                        },
                        "question_id": caso_actual['question_id'],
                        "question": caso_actual['question'],
                        "choices": opciones,
                        "ground_truth": {
                            "answer": caso_actual['ground_truth_answer'],
                            "solution": caso_actual['ground_truth_solution']
                        },
                        "error_type": caso_actual['error_type'],
                        "student_response": resp_estudiante,
                        "rol_profesor": codigo_rol_actual,
                        # Rúbrica objetivo (R1-R4) congelada en el momento de la captura: si
                        # ROL_A_RUBRICA se redefine más adelante, este registro conserva la que
                        # estaba vigente cuando se escribió, en vez de reinterpretarse con la nueva.
                        "rubrica_objetivo": ROL_A_RUBRICA.get(codigo_rol_actual),
                        "grupo_preguntas": st.session_state.grupo_preguntas,
                        "human_response": {
                            "selected_choice_text": opcion_humano,
                            "selected_choice_index": opciones.index(opcion_humano),
                            "explanation": respuesta_humano,
                            "ayuda_pedagogica_utilizada": st.session_state[tracker_key],
                            "segundos_en_pregunta": round(time.time() - st.session_state[inicio_key], 1),
                            "control_tecleo": leer_control_tecleo(control_tecleo)
                        }
                    }

                    try:
                        db.collection("evaluaciones").add(nuevo_registro)
                    except Exception as e:
                        st.error(f"No se pudo guardar tu respuesta, inténtalo de nuevo. (Error: {e})")
                    else:
                        st.session_state.indice += 1
                        st.rerun()

    else:
        st.success("¡Has completado las 20 evaluaciones! Muchísimas gracias por tu tiempo.\n\n"
                   "Si eres profesor/a de la universidad, pulsa «Volver al inicio» y entra en la parte extra, "
                   "al final de la página.")
        st.balloons()
        if st.button("🔄 Volver al inicio", type="primary"):
            st.session_state.empezado = False
            st.session_state.indice = 0
            st.session_state.id_evaluador_limpio = ""
            st.session_state.id_numerico = ""
            st.session_state.nombre_real = ""
            st.session_state.desplazamiento_rol = None
            st.session_state.grupo_preguntas = ""
            st.rerun()