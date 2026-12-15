# finanzas/portafolio.py
# Cálculos del portafolio personal: valoración de las compras (lotes), resumen por
# ticker con su peso en la cartera, peso por sector y simulador de compra. No depende de Streamlit:
# dashboard/pestanas/portafolio.py se encarga de la presentación y almacenamiento.py de guardar las posiciones.

import re

import numpy as np
import pandas as pd

COLUMNAS = ['Ticker', 'Fecha', 'Precio_Compra', 'Cantidad']


def posiciones_vacias():
    return pd.DataFrame({
        'Ticker': pd.Series(dtype='object'),
        'Fecha': pd.Series(dtype='object'),
        'Precio_Compra': pd.Series(dtype='float64'),
        'Cantidad': pd.Series(dtype='float64'),
    })


def limpiar_posiciones(df):
    """Normaliza lo que viene del editor: tickers en mayúsculas, fechas como date y
    descarta filas incompletas (sin ticker, precio <= 0 o cantidad <= 0)."""
    if df is None or len(df) == 0:
        return posiciones_vacias()
    df = df.reindex(columns=COLUMNAS).copy()
    df['Ticker'] = df['Ticker'].astype('string').str.strip().str.upper()
    df['Precio_Compra'] = pd.to_numeric(df['Precio_Compra'], errors='coerce')
    df['Cantidad'] = pd.to_numeric(df['Cantidad'], errors='coerce')
    fechas = pd.to_datetime(df['Fecha'], errors='coerce')
    # Una fecha imposible (antes de 1950 o en el futuro) se deja vacía
    fechas = fechas.where((fechas >= '1950-01-01') & (fechas <= pd.Timestamp.today()))
    df['Fecha'] = fechas.dt.date
    validas = (df['Ticker'].fillna('') != '') & (df['Precio_Compra'] > 0) & (df['Cantidad'] > 0)
    df = df[validas].copy()
    df['Ticker'] = df['Ticker'].astype(str)
    df['Fecha'] = df['Fecha'].astype('object').where(df['Fecha'].notna(), None)
    return df.reset_index(drop=True)


def valorar_lotes(posiciones, precios_actuales):
    """Agrega a cada compra su precio actual, costo, valor y ganancia (USD y %).
    `precios_actuales` es {ticker: precio}; un ticker sin precio queda con NaN."""
    lotes = limpiar_posiciones(posiciones)
    lotes['Precio_Actual'] = lotes['Ticker'].map(lambda t: precios_actuales.get(t, np.nan)).astype(float)
    lotes['Costo_USD'] = lotes['Precio_Compra'] * lotes['Cantidad']
    lotes['Valor_USD'] = lotes['Precio_Actual'] * lotes['Cantidad']
    lotes['Ganancia_USD'] = lotes['Valor_USD'] - lotes['Costo_USD']
    lotes['Ganancia_%'] = lotes['Ganancia_USD'] / lotes['Costo_USD'] * 100
    return lotes


def resumir_por_ticker(lotes):
    """Una fila por ticker (suma todas sus compras) con precio promedio y peso en la cartera.
    El peso se calcula sobre el valor actual de los tickers que tienen precio."""
    if lotes.empty:
        return pd.DataFrame(columns=['Ticker', 'Cantidad', 'Precio_Promedio', 'Precio_Actual',
                                     'Costo_USD', 'Valor_USD', 'Ganancia_USD', 'Ganancia_%', 'Peso_%'])
    res = lotes.groupby('Ticker', sort=False).agg(
        Cantidad=('Cantidad', 'sum'),
        Costo_USD=('Costo_USD', 'sum'),
        Precio_Actual=('Precio_Actual', 'first'),
    ).reset_index()
    res['Precio_Promedio'] = res['Costo_USD'] / res['Cantidad']
    res['Valor_USD'] = res['Precio_Actual'] * res['Cantidad']
    res['Ganancia_USD'] = res['Valor_USD'] - res['Costo_USD']
    res['Ganancia_%'] = res['Ganancia_USD'] / res['Costo_USD'] * 100
    total = res['Valor_USD'].sum(skipna=True)
    res['Peso_%'] = res['Valor_USD'] / total * 100 if total > 0 else np.nan
    res = res.sort_values('Valor_USD', ascending=False, na_position='last').reset_index(drop=True)
    return res[['Ticker', 'Cantidad', 'Precio_Promedio', 'Precio_Actual', 'Costo_USD',
                'Valor_USD', 'Ganancia_USD', 'Ganancia_%', 'Peso_%']]


# --- Peso por sector ---
# Nombres en español de los sectores de Yahoo. Las acciones traen "Financial Services" y los
# ETFs "financial_services": se comparan sin espacios, guiones ni mayúsculas.
SECTORES = {
    'technology': 'Tecnología', 'financialservices': 'Financiero', 'healthcare': 'Salud',
    'consumercyclical': 'Consumo discrecional', 'consumerdefensive': 'Consumo básico',
    'industrials': 'Industrial', 'energy': 'Energía', 'utilities': 'Servicios públicos',
    'realestate': 'Bienes raíces', 'basicmaterials': 'Materiales',
    'communicationservices': 'Comunicaciones',
}
SIN_SECTOR = 'Sin dato'


def nombre_sector(texto):
    """Nombre en español de un sector de Yahoo; si no es uno conocido, el texto tal cual."""
    if texto is None or str(texto).strip() in ('', 'N/A', 'General', 'Sin Sector'):
        return SIN_SECTOR
    clave = re.sub(r'[\s_\-]', '', str(texto)).lower()
    return SECTORES.get(clave, str(texto).strip())


def exposicion_fondo(sectores, clases=None):
    """Reparto de un ETF por sector ({sector: fracción}, suma 1) a partir de lo que publica Yahoo:
    `sectores` = pesos de su parte en acciones por sector y `clases` = peso en acciones, bonos,
    efectivo y otros. Lo que no es acciones queda como "Bonos", "Efectivo" u "Otros".
    Devuelve {} si no hay datos."""
    clases = {k: float(v) for k, v in (clases or {}).items() if v is not None and pd.notna(v)}
    sectores = {k: float(v) for k, v in (sectores or {}).items() if v is not None and pd.notna(v) and v > 0}
    fuera = {
        'Bonos': clases.get('bondPosition', 0.0),
        'Efectivo': clases.get('cashPosition', 0.0),
        'Otros': sum(clases.get(k, 0.0) for k in ('preferredPosition', 'convertiblePosition', 'otherPosition')),
    }
    fuera = {k: v for k, v in fuera.items() if v > 0}   # efectivo negativo (apalancados): se ignora
    suma = sum(sectores.values())
    acciones = clases.get('stockPosition')
    if acciones is None:
        acciones = max(1.0 - sum(fuera.values()), 0.0) if suma > 0 else 0.0
    reparto = dict(fuera)
    if suma > 0 and acciones > 0:
        for clave, peso in sectores.items():
            nombre = nombre_sector(clave)
            reparto[nombre] = reparto.get(nombre, 0.0) + acciones * peso / suma
    elif acciones > 0:
        reparto['Otros'] = reparto.get('Otros', 0.0) + acciones
    total = sum(reparto.values())
    return {k: v / total for k, v in reparto.items()} if total > 0 else {}


def pesos_por_sector(resumen, exposiciones):
    """Valor y peso de la cartera por sector. `resumen` es resumir_por_ticker y `exposiciones`
    es {ticker: {sector: fracción}} (una acción = {su sector: 1}; un ETF, su reparto).
    Un ticker sin exposición cuenta como "Sin dato". Columnas: Sector, Valor_USD, Peso_%, Tickers."""
    filas = []
    for _, fila in resumen.iterrows():
        valor = fila['Valor_USD']
        if pd.isna(valor) or valor <= 0:
            continue
        reparto = exposiciones.get(fila['Ticker']) or {SIN_SECTOR: 1.0}
        for sector, fraccion in reparto.items():
            filas.append({'Sector': sector, 'Ticker': fila['Ticker'], 'Valor_USD': valor * fraccion})
    if not filas:
        return pd.DataFrame(columns=['Sector', 'Valor_USD', 'Peso_%', 'Tickers'])
    datos = pd.DataFrame(filas)
    datos = datos[datos['Valor_USD'] > 0]
    # Tickers que aportan a cada sector, del que más aporta al que menos
    tickers = (datos.sort_values('Valor_USD', ascending=False)
               .groupby('Sector', sort=False)['Ticker'].agg(lambda t: ', '.join(dict.fromkeys(t))))
    res = datos.groupby('Sector')['Valor_USD'].sum().to_frame()
    res['Tickers'] = tickers
    res['Peso_%'] = res['Valor_USD'] / res['Valor_USD'].sum() * 100
    return (res.sort_values('Valor_USD', ascending=False).reset_index()
            [['Sector', 'Valor_USD', 'Peso_%', 'Tickers']])


def ganancia_por_sector(resumen, exposiciones):
    """Ganancia / pérdida aproximada por sector. Cada ticker reparte su costo y su valor actual
    entre sus sectores con la misma fracción de `exposiciones` (ver pesos_por_sector): una acción
    va completa a su sector y un ETF se divide según su composición de hoy, suponiendo que todas
    sus partes rindieron lo mismo que el ETF. Solo entran los tickers con precio actual.
    Columnas: Sector, Costo_USD, Valor_USD, Ganancia_USD, Ganancia_% (sobre lo invertido en el
    sector), Aporte_% (puntos que suma a la ganancia % de toda la cartera) y Tickers."""
    columnas = ['Sector', 'Costo_USD', 'Valor_USD', 'Ganancia_USD', 'Ganancia_%', 'Aporte_%', 'Tickers']
    filas = []
    for _, fila in resumen.iterrows():
        costo, valor = fila['Costo_USD'], fila['Valor_USD']
        if pd.isna(costo) or pd.isna(valor) or costo <= 0:
            continue
        reparto = exposiciones.get(fila['Ticker']) or {SIN_SECTOR: 1.0}
        for sector, fraccion in reparto.items():
            if fraccion > 0:
                filas.append({'Sector': sector, 'Ticker': fila['Ticker'], 'Costo_USD': costo * fraccion,
                              'Valor_USD': valor * fraccion, 'Ganancia_USD': (valor - costo) * fraccion})
    if not filas:
        return pd.DataFrame(columns=columnas)
    datos = pd.DataFrame(filas)
    # Tickers de cada sector, del que más ganancia aporta (en valor absoluto) al que menos
    tickers = (datos.assign(orden=datos['Ganancia_USD'].abs()).sort_values('orden', ascending=False)
               .groupby('Sector', sort=False)['Ticker'].agg(lambda t: ', '.join(dict.fromkeys(t))))
    res = datos.groupby('Sector')[['Costo_USD', 'Valor_USD', 'Ganancia_USD']].sum()
    res['Ganancia_%'] = res['Ganancia_USD'] / res['Costo_USD'] * 100
    res['Aporte_%'] = res['Ganancia_USD'] / res['Costo_USD'].sum() * 100
    res['Tickers'] = tickers
    return res.sort_values('Ganancia_USD', ascending=False).reset_index()[columnas]


def totales(lotes):
    """Costo, valor y ganancia de la cartera, solo con las compras que tienen precio actual."""
    con_precio = lotes[lotes['Precio_Actual'].notna()] if not lotes.empty else lotes
    costo = float(con_precio['Costo_USD'].sum()) if not con_precio.empty else 0.0
    valor = float(con_precio['Valor_USD'].sum()) if not con_precio.empty else 0.0
    ganancia = valor - costo
    return {
        'costo': costo,
        'valor': valor,
        'ganancia': ganancia,
        'ganancia_pct': ganancia / costo * 100 if costo > 0 else np.nan,
        'sin_precio': sorted(set(lotes.loc[lotes['Precio_Actual'].isna(), 'Ticker'])) if not lotes.empty else [],
    }


def simular_compra(lotes, ticker, cantidad, precio, variacion_pct=0.0):
    """Simula comprar `cantidad` de `ticker` a `precio` (el de la fecha de consulta) y que
    después el precio de ese ticker cambie `variacion_pct` %.

    Compara la cartera sin la compra y con la compra, ambas con la misma variación de precio,
    y devuelve un dict con los totales, el peso y el precio promedio del ticker en cada caso."""
    ticker = str(ticker).strip().upper()
    factor = 1 + variacion_pct / 100
    monto = cantidad * precio

    def escenario(base):
        base = base.copy()
        es_ticker = base['Ticker'] == ticker
        # Si el ticker ya está en la cartera, su precio actual pasa a ser el de la simulación
        base.loc[es_ticker, 'Precio_Actual'] = precio * factor
        base['Valor_USD'] = base['Precio_Actual'] * base['Cantidad']
        base['Ganancia_USD'] = base['Valor_USD'] - base['Costo_USD']
        t = totales(base)
        valor_ticker = float(base.loc[es_ticker, 'Valor_USD'].sum())
        cant_ticker = float(base.loc[es_ticker, 'Cantidad'].sum())
        costo_ticker = float(base.loc[es_ticker, 'Costo_USD'].sum())
        t['peso_ticker_pct'] = valor_ticker / t['valor'] * 100 if t['valor'] > 0 else np.nan
        t['cantidad_ticker'] = cant_ticker
        t['precio_promedio_ticker'] = costo_ticker / cant_ticker if cant_ticker > 0 else np.nan
        return t

    compra = pd.DataFrame([{
        'Ticker': ticker, 'Fecha': None, 'Precio_Compra': precio, 'Cantidad': cantidad,
        'Precio_Actual': precio, 'Costo_USD': monto, 'Valor_USD': monto,
        'Ganancia_USD': 0.0, 'Ganancia_%': 0.0,
    }])
    base = lotes if not lotes.empty else compra.iloc[0:0]
    sin_compra = escenario(base)
    con_compra = escenario(pd.concat([base, compra], ignore_index=True))
    return {
        'ticker': ticker,
        'monto': monto,
        'ganancia_compra': monto * (factor - 1),
        'sin_compra': sin_compra,
        'con_compra': con_compra,
        'delta_ganancia': con_compra['ganancia'] - sin_compra['ganancia'],
    }


# ------------------------------------------------------------------------------
# Ventas: cada fila es la parte de UNA compra que se vendió (si una venta toma acciones
# de varias compras, queda una fila por compra, cada una con su propio costo).
# ------------------------------------------------------------------------------
COLUMNAS_VENTAS = ['Ticker', 'Fecha_Compra', 'Precio_Compra', 'Fecha_Venta', 'Precio_Venta', 'Cantidad']
TOLERANCIA = 1e-9


def ventas_vacias():
    return pd.DataFrame({
        'Ticker': pd.Series(dtype='object'),
        'Fecha_Compra': pd.Series(dtype='object'),
        'Precio_Compra': pd.Series(dtype='float64'),
        'Fecha_Venta': pd.Series(dtype='object'),
        'Precio_Venta': pd.Series(dtype='float64'),
        'Cantidad': pd.Series(dtype='float64'),
    })


def _fechas(serie):
    fechas = pd.to_datetime(serie, errors='coerce')
    fechas = fechas.where((fechas >= '1950-01-01') & (fechas <= pd.Timestamp.today()))
    return fechas.dt.date.astype('object').where(fechas.notna(), None)


def limpiar_ventas(df):
    """Normaliza la tabla de ventas: tickers en mayúsculas, fechas como date (la de compra
    puede faltar) y descarta filas sin ticker, sin fecha de venta o con precios o cantidad <= 0."""
    if df is None or len(df) == 0:
        return ventas_vacias()
    df = df.reindex(columns=COLUMNAS_VENTAS).copy()
    df['Ticker'] = df['Ticker'].astype('string').str.strip().str.upper()
    for col in ('Precio_Compra', 'Precio_Venta', 'Cantidad'):
        df[col] = pd.to_numeric(df[col], errors='coerce')
    df['Fecha_Compra'] = _fechas(df['Fecha_Compra'])
    df['Fecha_Venta'] = _fechas(df['Fecha_Venta'])
    validas = ((df['Ticker'].fillna('') != '') & df['Fecha_Venta'].notna() & (df['Precio_Compra'] > 0)
               & (df['Precio_Venta'] > 0) & (df['Cantidad'] > 0))
    df = df[validas].copy()
    df['Ticker'] = df['Ticker'].astype(str)
    return df.reset_index(drop=True)


def valorar_ventas(ventas):
    """Agrega a cada venta su costo, ingreso, ganancia realizada (USD y %) y los días que se tuvo."""
    v = limpiar_ventas(ventas)
    v['Costo_USD'] = v['Precio_Compra'] * v['Cantidad']
    v['Ingreso_USD'] = v['Precio_Venta'] * v['Cantidad']
    v['Ganancia_USD'] = v['Ingreso_USD'] - v['Costo_USD']
    v['Ganancia_%'] = v['Ganancia_USD'] / v['Costo_USD'] * 100
    compra = pd.to_datetime(v['Fecha_Compra'], errors='coerce')
    venta = pd.to_datetime(v['Fecha_Venta'], errors='coerce')
    v['Dias'] = (venta - compra).dt.days.astype('Float64')
    return v


def totales_ventas(ventas):
    """Ganancia realizada total y su desglose."""
    v = valorar_ventas(ventas)
    costo, ingreso = float(v['Costo_USD'].sum()), float(v['Ingreso_USD'].sum())
    ganancia = ingreso - costo
    return {
        'costo': costo,
        'ingreso': ingreso,
        'ganancia': ganancia,
        'ganancia_pct': ganancia / costo * 100 if costo > 0 else np.nan,
        'n_ventas': len(v),
        'ganadoras': int((v['Ganancia_USD'] > 0).sum()),
        'perdedoras': int((v['Ganancia_USD'] < 0).sum()),
    }


def lotes_de(posiciones, ticker):
    """Compras de `ticker` en el orden en que se venderían con FIFO (la más antigua primero;
    las que no tienen fecha, al final). Conserva el índice de `posiciones`."""
    p = limpiar_posiciones(posiciones)
    lotes = p[p['Ticker'] == str(ticker).strip().upper()].copy()
    lotes['_orden'] = pd.to_datetime(lotes['Fecha'], errors='coerce')
    return lotes.sort_values('_orden', na_position='last', kind='stable').drop(columns='_orden')


def registrar_venta(posiciones, ticker, cantidad, precio_venta, fecha_venta, lotes=None):
    """Vende `cantidad` de `ticker` a `precio_venta` el `fecha_venta`.

    Toma las acciones de las compras en el orden de `lotes` (índices de las filas de
    `posiciones` limpias) o, si no se da, de la más antigua a la más nueva (FIFO). Una compra
    vendida por completo desaparece; una vendida en parte queda con la cantidad restante.

    Devuelve (posiciones restantes, filas nuevas de ventas). Lanza ValueError si no alcanza."""
    ticker = str(ticker).strip().upper()
    p = limpiar_posiciones(posiciones)
    if not (cantidad > 0) or not (precio_venta > 0):
        raise ValueError('La cantidad y el precio de venta deben ser mayores que 0.')
    if lotes is None:
        orden = list(lotes_de(p, ticker).index)
    else:
        orden = [i for i in lotes if i in p.index and p.loc[i, 'Ticker'] == ticker]
    disponible = float(p.loc[orden, 'Cantidad'].sum())
    if cantidad > disponible + TOLERANCIA:
        raise ValueError(f'Solo tienes {disponible:,.4g} de {ticker} en las compras elegidas.')

    filas, pendiente = [], float(cantidad)
    for i in orden:
        if pendiente <= TOLERANCIA:
            break
        tomada = min(pendiente, float(p.loc[i, 'Cantidad']))
        filas.append({'Ticker': ticker, 'Fecha_Compra': p.loc[i, 'Fecha'],
                      'Precio_Compra': float(p.loc[i, 'Precio_Compra']), 'Fecha_Venta': fecha_venta,
                      'Precio_Venta': float(precio_venta), 'Cantidad': tomada})
        p.loc[i, 'Cantidad'] = float(p.loc[i, 'Cantidad']) - tomada
        pendiente -= tomada
    restantes = p[p['Cantidad'] > TOLERANCIA].reset_index(drop=True)
    return restantes, limpiar_ventas(pd.DataFrame(filas))
