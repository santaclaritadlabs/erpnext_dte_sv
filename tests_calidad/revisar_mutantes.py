"""Después de `mutmut run`: falla si queda vivo un mutante de reglas/ que no está en la lista de equivalentes.

Un mutante equivalente cambia el código sin cambiar lo que hace, y ninguna prueba puede detectarlo. Los demás se
matan con una prueba. Uso: python tests_calidad/revisar_mutantes.py"""

import re
import subprocess
import sys
from collections import Counter

P = "erpnext_dte_sv.reglas."
# (función, resultado): cuántos, y por qué ninguna prueba los detecta.
ACEPTADOS = {
	(P + "acciones.x_del_dte", "survived"): 1,  # `=` en vez de `+=` sobre la lista todavía vacía
	(
		P + "archivo.x__luminancia",
		"survived",
	): 1,  # `<` en vez de `<=` en el punto donde las dos fórmulas dan lo mismo
	(
		P + "archivo.x_error_color",
		"survived",
	): 1,  # `>` en vez de `>=`: ningún color da un contraste de 4.5 exacto
	(P + "bitacora.x_canonico", "survived"): 1,  # ensure_ascii=None vale lo mismo que False
	(P + "calculo.x__cargo", "survived"): 2,  # con precio cero, ni la tasa ni el IVA incluido cambian nada
	(P + "constancia_renta.x_leer_numero", "survived"): 1,  # el valor por omisión "XXXX" tampoco es un número
	(P + "contingencia.x_situacion_contingencia", "survived"): 1,  # `/` en vez de `//` dentro de int()
	(P + "documento.x_cifra", "survived"): 1,  # max() sin el 0: el mínimo de decimales nunca es negativo
	(P + "documento.x_compacto", "survived"): 1,  # ensure_ascii=None vale lo mismo que False
	(P + "documento.x_miles", "survived"): 1,  # Decimal(2).scaleb(): al redondear solo cuenta el exponente
	(
		P + "documento.x_texto",
		"survived",
	): 1,  # la misma expresión regular con las letras hexadecimales en mayúscula
	(
		P + "documento.x_total_en_letras",
		"survived",
	): 1,  # `* 101`: con dos decimales los centavos salen iguales
	(P + "fex.x_calcular", "survived"): 1,  # con_iva=None vale lo mismo que False
	(P + "fex.x_tipo_de_regimen", "survived"): 1,  # el valor por omisión "XXXX" tampoco es un régimen
	(P + "formatos.x_solo_digitos", "survived"): 1,  # el valor por omisión "XXXX" tampoco tiene dígitos
	(P + "fse.x_calcular", "survived"): 2,  # con tasa cero, los precios con IVA y sin IVA son iguales
	(P + "originales.x_leer_invalidacion", "survived"): 1,  # ensure_ascii=None vale lo mismo que False
	(P + "recuperacion.x__operacion", "survived"): 1,  # `not in` en los dos lados que se comparan
	(P + "renta.x__comparable", "survived"): 1,  # otro separador: los dos textos que se comparan lo llevan
	(
		P + "respuesta.x_se_puede_reutilizar",
		"survived",
	): 1,  # el valor por omisión "XXXX" tampoco dice «EXISTE»
	(
		P + "retorno.x__pasar_a_compra",
		"survived",
	): 3,  # zip() sin strict: el cuerpo tiene una línea por cada línea
	(P + "retorno.x__repartir", "survived"): 3,  # lo mismo: una base por línea
	(
		P + "validacion.x__revisar_turismo",
		"survived",
	): 1,  # `or 2`: sin ventas de esa clase, el descuento es cero
	(P + "validacion.x_etiqueta", "timeout"): 3,  # el ciclo no termina: la prueba lo detecta por tiempo
}


def main():
	salida = subprocess.run(
		[sys.executable, "-m", "mutmut", "results"], capture_output=True, text=True, check=True
	).stdout
	vivos = Counter(re.findall(r"^\s*(\S+?)__mutmut_\d+: (\w[\w ]*)$", salida, re.M))
	if vivos == ACEPTADOS:
		print(f"Mutantes: solo quedan los {sum(ACEPTADOS.values())} equivalentes aceptados.")
		return 0
	for clave in sorted(set(vivos) | set(ACEPTADOS)):
		if vivos.get(clave, 0) != ACEPTADOS.get(clave, 0):
			print(f"{clave[0]} ({clave[1]}): hay {vivos.get(clave, 0)}, aceptados {ACEPTADOS.get(clave, 0)}")
	print(
		"Mata el mutante con una prueba (mutmut show <nombre>) o, si es equivalente, corrige la lista ACEPTADOS."
	)
	return 1


if __name__ == "__main__":
	sys.exit(main())
