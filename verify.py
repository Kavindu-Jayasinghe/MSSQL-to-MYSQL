import pymssql, pymysql
s=pymssql.connect(server='MSSQL_HOST',port=1433,user='MSSQL_USER',password='MSSQL_Pass',database='MSSQL_DB_NAME',tds_version='7.4')
d=pymysql.connect(host='MYSQL_HOST',port=3306,user='MYSQL_USER',password='MYSQL_Pass',database='MYSQL_DB_NAME')
sc=s.cursor(); dc=d.cursor()
sc.execute("SELECT t.name, SUM(p.row_count) FROM sys.tables t JOIN sys.dm_db_partition_stats p ON p.object_id=t.object_id AND p.index_id IN(0,1) GROUP BY t.name")
src={r[0]:int(r[1]) for r in sc.fetchall()}
mism=[]; total_s=0; total_d=0
for t,sn in src.items():
    dc.execute(f"SELECT COUNT(*) FROM `{t}`"); dn=dc.fetchone()[0]
    total_s+=sn; total_d+=dn
    if sn!=dn: mism.append((t,sn,dn))
print(f"Tables compared : {len(src)}")
print(f"MSSQL total rows: {total_s}")
print(f"MySQL total rows: {total_d}")
print(f"Mismatches      : {len(mism)}")
for t,a,b in mism[:50]: print(f"  {t}: mssql={a} mysql={b}")
