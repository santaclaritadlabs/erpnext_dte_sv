"""El módulo de reglas de cada tipo de DTE que el conector emite. Todos tienen FIJOS, calcular(d) y armar(d);
los de una venta, también error_cliente(v); el de una compra, error_proveedor(v)."""

from erpnext_dte_sv.reglas import ccf, cde, cle, cre, fe, fex, fse, nde, nota_retencion, notas, nre, retorno
from erpnext_dte_sv.reglas.configuracion import (
	CREDITO_FISCAL,
	DONACION,
	EXPORTACION,
	FACTURA,
	LIQUIDACION,
	NOTA_CREDITO,
	NOTA_DEBITO,
	REMISION,
	RETENCION,
	RETORNO,
	SUJETO_EXCLUIDO,
)

REGLAS = {
	FACTURA: fe,
	CREDITO_FISCAL: ccf,
	REMISION: nre,
	NOTA_CREDITO: notas,
	NOTA_DEBITO: nde,
	RETENCION: cre,
	LIQUIDACION: cle,
	EXPORTACION: fex,
	SUJETO_EXCLUIDO: fse,
	DONACION: cde,
	RETORNO: retorno,
}
# Las reglas con que se ajusta cada tipo de venta o de compra. Los tres módulos tienen error_original, error_plazo, por_acreditar,
# error_tope, ORIGINAL_RECHAZADO, SECCION y msg_original_rechazado.
DE_AJUSTE = {
	FACTURA: retorno,
	EXPORTACION: retorno,
	SUJETO_EXCLUIDO: retorno,
	CREDITO_FISCAL: notas,
	RETENCION: nota_retencion,
}
