#!/usr/bin/env python3
"""Migrate schema + data from MSSQL TBS_Master -> MySQL 5.7 TBS_Master."""
import pymssql, pymysql, sys, traceback

SRC = dict(server='MSSQL HOST', port=1433, user='MSSQL_USER', password='MSSQL_Pass',
           database='MSSQL_DB_NAME', tds_version='7.4')
DST = dict(host='MYSQL HOST', port=3306, user='MYSQL_USER', password='MYSQL_Pass',
           database='MYSQL_DB_NAME', charset='utf8mb4', local_infile=True)

BATCH = 2000

def log(m): print(m, flush=True)

def map_type(dt, clen, prec, scale, dtp):
    dt = (dt or '').lower()
    if dt == 'bit': return 'TINYINT(1)'
    if dt == 'tinyint': return 'TINYINT UNSIGNED'
    if dt == 'smallint': return 'SMALLINT'
    if dt == 'int': return 'INT'
    if dt == 'bigint': return 'BIGINT'
    if dt in ('decimal', 'numeric'): return f'DECIMAL({prec or 18},{scale or 0})'
    if dt == 'money': return 'DECIMAL(19,4)'
    if dt == 'smallmoney': return 'DECIMAL(10,4)'
    if dt == 'float': return 'DOUBLE'
    if dt == 'real': return 'FLOAT'
    if dt in ('char', 'nchar'):
        n = clen if clen and clen > 0 else 1
        return f'CHAR({n})' if n <= 255 else f'VARCHAR({n})'
    if dt in ('varchar', 'nvarchar'):
        if clen is None or clen < 0: return 'LONGTEXT'
        if clen > 16383: return 'LONGTEXT'
        return f'VARCHAR({clen})'
    if dt in ('text', 'ntext', 'xml'): return 'LONGTEXT'
    if dt == 'date': return 'DATE'
    if dt in ('datetime', 'smalldatetime'): return 'DATETIME'
    if dt == 'datetime2': return f'DATETIME({min(dtp or 6, 6)})'
    if dt == 'datetimeoffset': return 'VARCHAR(40)'
    if dt == 'time': return f'TIME({min(dtp or 6, 6)})'
    if dt == 'uniqueidentifier': return 'CHAR(36)'
    if dt == 'binary': return f'BINARY({clen or 1})'
    if dt == 'varbinary': return 'LONGBLOB' if (clen is None or clen < 0) else f'VARBINARY({clen})'
    if dt == 'image': return 'LONGBLOB'
    return 'LONGTEXT'  # sql_variant, hierarchyid, geography, etc.

# ---- read MSSQL metadata ----
log("Connecting to MSSQL...")
s = pymssql.connect(**SRC)
sc = s.cursor(as_dict=True)

sc.execute("""
SELECT c.TABLE_SCHEMA s, c.TABLE_NAME t, c.COLUMN_NAME col, c.ORDINAL_POSITION op,
       c.DATA_TYPE dt, c.CHARACTER_MAXIMUM_LENGTH clen, c.NUMERIC_PRECISION prec,
       c.NUMERIC_SCALE scale, c.DATETIME_PRECISION dtp, c.IS_NULLABLE nul,
       COLUMNPROPERTY(OBJECT_ID(QUOTENAME(c.TABLE_SCHEMA)+'.'+QUOTENAME(c.TABLE_NAME)),c.COLUMN_NAME,'IsIdentity') ident
FROM INFORMATION_SCHEMA.COLUMNS c
JOIN INFORMATION_SCHEMA.TABLES tb ON tb.TABLE_NAME=c.TABLE_NAME AND tb.TABLE_SCHEMA=c.TABLE_SCHEMA
WHERE tb.TABLE_TYPE='BASE TABLE'
ORDER BY c.TABLE_SCHEMA, c.TABLE_NAME, c.ORDINAL_POSITION
""")
cols = sc.fetchall()

sc.execute("""
SELECT tc.TABLE_SCHEMA s, tc.TABLE_NAME t, k.COLUMN_NAME col, k.ORDINAL_POSITION op
FROM INFORMATION_SCHEMA.TABLE_CONSTRAINTS tc
JOIN INFORMATION_SCHEMA.KEY_COLUMN_USAGE k ON tc.CONSTRAINT_NAME=k.CONSTRAINT_NAME AND tc.TABLE_SCHEMA=k.TABLE_SCHEMA
WHERE tc.CONSTRAINT_TYPE='PRIMARY KEY'
ORDER BY tc.TABLE_SCHEMA, tc.TABLE_NAME, k.ORDINAL_POSITION
""")
pkrows = sc.fetchall()

sc.execute("""
SELECT sch.name s, t.name t, i.name idx, i.is_unique uniq, c.name col, ic.key_ordinal ko
FROM sys.indexes i
JOIN sys.tables t ON t.object_id=i.object_id
JOIN sys.schemas sch ON sch.schema_id=t.schema_id
JOIN sys.index_columns ic ON ic.object_id=i.object_id AND ic.index_id=i.index_id AND ic.is_included_column=0
JOIN sys.columns c ON c.object_id=ic.object_id AND c.column_id=ic.column_id
WHERE i.is_primary_key=0 AND i.is_unique_constraint=0 AND i.type IN (1,2) AND i.name IS NOT NULL
ORDER BY sch.name, t.name, i.name, ic.key_ordinal
""")
idxrows = sc.fetchall()

# organize
tables = {}   # (s,t) -> list of col dicts
for c in cols:
    tables.setdefault((c['s'], c['t']), []).append(c)
pks = {}
for r in pkrows:
    pks.setdefault((r['s'], r['t']), []).append(r['col'])
idxs = {}      # (s,t) -> {idxname: {'uniq':bool,'cols':[...]}}
for r in idxrows:
    d = idxs.setdefault((r['s'], r['t']), {}).setdefault(r['idx'], {'uniq': bool(r['uniq']), 'cols': []})
    d['cols'].append(r['col'])

log(f"Tables: {len(tables)}  PKs: {len(pks)}  Indexes: {sum(len(v) for v in idxs.values())}")

# ---- connect MySQL ----
log("Connecting to MySQL...")
d = pymysql.connect(**DST)
dc = d.cursor()
dc.execute("SET FOREIGN_KEY_CHECKS=0")
dc.execute("SET UNIQUE_CHECKS=0")
dc.execute("SET sql_mode=''")
dc.execute("SET SESSION innodb_strict_mode=OFF")

def build_create(key, collist):
    s_, t_ = key
    pk = pks.get(key, [])
    parts = []
    ident_col = None
    pkset = set(pk)
    for c in collist:
        coltype = map_type(c['dt'], c['clen'], c['prec'], c['scale'], c['dtp'])
        nn = 'NOT NULL' if c['nul'] == 'NO' else 'NULL'
        extra = ''
        if c['ident'] and c['col'] in pkset and len(pk) == 1:
            extra = ' AUTO_INCREMENT'
            ident_col = c['col']
        parts.append(f"  `{c['col']}` {coltype} {nn}{extra}")
    if pk:
        parts.append("  PRIMARY KEY (" + ",".join(f"`{p}`" for p in pk) + ")")
    body = ",\n".join(parts)
    return f"CREATE TABLE `{t_}` (\n{body}\n) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 ROW_FORMAT=DYNAMIC;"

created, skipped, data_done = [], [], []
fail = []

# 1) create tables (retry with TEXT fallback on row-size error)
for key, collist in tables.items():
    t_ = key[1]
    dc.execute(f"DROP TABLE IF EXISTS `{t_}`")
    ddl = build_create(key, collist)
    try:
        dc.execute(ddl)
        created.append(t_)
    except Exception as e:
        if e.args and e.args[0] in (1118, 1074):  # row too large / col len too big
            ddl2 = ddl
            for c in collist:
                if c['dt'].lower() in ('varchar', 'nvarchar') and c['clen'] and 0 < c['clen'] <= 16383:
                    ddl2 = ddl2.replace(f"`{c['col']}` VARCHAR({c['clen']})", f"`{c['col']}` TEXT")
            try:
                dc.execute(f"DROP TABLE IF EXISTS `{t_}`"); dc.execute(ddl2)
                created.append(t_); log(f"  [textfix] {t_}")
            except Exception as e2:
                fail.append((t_, 'create', str(e2))); log(f"  [FAIL create] {t_}: {e2}")
        else:
            fail.append((t_, 'create', str(e))); log(f"  [FAIL create] {t_}: {e}")
d.commit()
log(f"Created {len(created)} tables. Create failures: {len([f for f in fail if f[1]=='create'])}")

# 2) copy data
def conv(v):
    return int(v) if isinstance(v, bool) else v

for key, collist in tables.items():
    s_, t_ = key
    if t_ not in created: continue
    colnames = [c['col'] for c in collist]
    qcols = ",".join(f"[{c}]" for c in colnames)
    rc = s.cursor()
    try:
        rc.execute(f"SELECT {qcols} FROM [{s_}].[{t_}]")
    except Exception as e:
        fail.append((t_, 'select', str(e))); log(f"  [FAIL select] {t_}: {e}"); continue
    ins = f"INSERT INTO `{t_}` (" + ",".join(f"`{c}`" for c in colnames) + ") VALUES (" + ",".join(["%s"]*len(colnames)) + ")"
    total = 0
    while True:
        rows = rc.fetchmany(BATCH)
        if not rows: break
        data = [tuple(conv(v) for v in r) for r in rows]
        try:
            dc.executemany(ins, data); total += len(data)
        except Exception:
            # batch failed -> row by row
            for r in data:
                try: dc.execute(ins, r); total += 1
                except Exception as e:
                    fail.append((t_, 'row', str(e)[:120]))
        d.commit()
    data_done.append((t_, total))
    log(f"  {t_}: {total} rows")

# 3) secondary indexes
idx_made = 0
for key, idxmap in idxs.items():
    t_ = key[1]
    if t_ not in created: continue
    for iname, info in idxmap.items():
        cols_ = ",".join(f"`{c}`" for c in info['cols'])
        uq = 'UNIQUE ' if info['uniq'] else ''
        safe = (t_ + '_' + iname)[:60]
        try:
            dc.execute(f"CREATE {uq}INDEX `{safe}` ON `{t_}` ({cols_})"); idx_made += 1
        except Exception as e:
            fail.append((t_, 'index', f"{iname}: {str(e)[:100]}"))
d.commit()

dc.execute("SET FOREIGN_KEY_CHECKS=1")
d.commit()

log("\n===== SUMMARY =====")
log(f"Tables created : {len(created)} / {len(tables)}")
log(f"Tables w/ data : {len(data_done)}")
log(f"Total rows     : {sum(n for _, n in data_done)}")
log(f"Indexes made   : {idx_made}")
log(f"Failures       : {len(fail)}")
for f in fail[:40]:
    log(f"  - {f[0]} [{f[1]}] {f[2]}")
