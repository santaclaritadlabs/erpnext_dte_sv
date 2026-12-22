"""El módulo de reglas de cada tipo de DTE que el conector emite. Todos tienen FIJOS, calcular(d) y armar(d);
los de una venta, también error_cliente(v)."""

from erpnext_dte_sv.reglas import ccf, cle, fe, fex, nde, notas, retorno
from erpnext_dte_sv.reglas.configuracion import (
	CREDITO_FISCAL,
	EXPORTACION,
	FACTURA,
	LIQUIDACION,
	NOTA_CREDITO,
	NOTA_DEBITO,
	RETORNO,
)

REGLAS = {
	FACTURA: fe,
	CREDITO_FISCAL: ccf,
	NOTA_CREDITO: notas,
	NOTA_DEBITO: nde,
	LIQUIDACION: cle,
	EXPORTACION: fex,
	RETORNO: retorno,
}
# Las reglas con que se ajusta cada tipo de venta. Los dos módulos tienen error_original, error_plazo, por_acreditar,
# error_tope, ORIGINAL_RECHAZADO, SECCION y msg_original_rechazado.
DE_AJUSTE = {FACTURA: retorno, CREDITO_FISCAL: notas, EXPORTACION: retorno}
