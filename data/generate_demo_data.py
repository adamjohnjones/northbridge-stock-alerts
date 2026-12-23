"""Synthetic data for a FICTIONAL medical-supplies distributor (Northbridge Health Supply).
All names/numbers are randomly generated. No real company or client data."""
import csv, random, datetime as dt
random.seed(42)
START, END = dt.date(2025,1,1), dt.date(2026,11,30)

branches = [(1,"Madrid","Centre"),(2,"Barcelona","North-East"),(3,"Valencia","East"),(4,"Sevilla","South"),(5,"Bilbao","North")]
cats = {"Gloves & PPE":(0.35,2,9),"Wound Care":(0.42,3,22),"Diagnostics":(0.38,8,95),"Syringes & Needles":(0.30,4,30),
        "Orthopaedics":(0.45,15,180),"Dental Supplies":(0.40,5,70),"Mobility Aids":(0.33,40,420),"Surgical Disposables":(0.28,6,60)}
suppliers = ["MedixPro","CarePoint Labs","Alba Sanitaria","Nordic Clinical","Vitalis Trading","Quillamed","SterileOne","Helix Devices"]
products=[]; pid=1
for cat,(margin,lo,hi) in cats.items():
    for i in range(15):
        cost = round(random.uniform(lo,hi),2)
        m = max(0.06, random.gauss(margin,0.08))
        if random.random()<0.07: m = random.uniform(0.02,0.08)   # a few low-margin traps
        price = round(cost/(1-m),2)
        products.append(dict(product_id=pid,sku=f"NB-{pid:04d}",product_name=f"{cat.split(' ')[0]} item {i+1:02d}",category=cat,
            supplier=random.choice(suppliers),unit_cost=cost,list_price=price,reorder_level=random.choice([40,60,80,120,200]),
            lead_time_days=random.choice([3,5,7,10,14,21]),popularity=random.paretovariate(1.4)))
        pid+=1
ctypes = {"Hospital":(8,3.0),"Clinic":(40,1.2),"Pharmacy":(45,1.0),"Care Home":(30,0.9),"Dental Practice":(27,0.8)}
cities = {b[0]:b[1] for b in branches}
customers=[]; cid=1
for t,(n,w) in ctypes.items():
    for _ in range(n):
        b=random.choice(branches)
        customers.append(dict(customer_id=cid,customer_name=f"{t} {random.choice(['San','Santa','Nuestra Sra.','Del','Costa','Sierra','Rio','Norte','Sur','Central'])} {random.choice(['Marina','Pablo','Lucia','Valle','Mar','Puente','Real','Jardin','Alto','Nuevo'])} {cid}",
            customer_type=t,branch_id=b[0],city=b[1],weight=w*random.paretovariate(2.0)))
        cid+=1
reps = {1:["Lucia Ortega","Marc Vidal"],2:["Jordi Puig","Elena Ruiz"],3:["Carlos Mena"],4:["Irene Castro","Pablo Gil"],5:["Nerea Aldama"]}

def w(path,rows):
    with open(path,"w",newline="",encoding="utf-8") as f:
        wr=csv.DictWriter(f,fieldnames=list(rows[0].keys())); wr.writeheader(); wr.writerows(rows)

# dim_date
d=START; dates=[]
while d<=END:
    dates.append(dict(date=d.isoformat(),year=d.year,quarter=f"Q{(d.month-1)//3+1}",month_num=d.month,month=d.strftime("%b"),year_month=d.strftime("%Y-%m"),week=d.isocalendar()[1],weekday=d.strftime("%a"),is_weekend=int(d.weekday()>=5)))
    d+=dt.timedelta(days=1)
w("dim_date.csv",dates)
w("dim_branch.csv",[dict(branch_id=b[0],branch=b[1],region=b[2]) for b in branches])
w("dim_product.csv",[{k:v for k,v in p.items() if k!="popularity"} for p in products])
w("dim_customer.csv",[{k:v for k,v in c.items() if k!="weight"} for c in customers])

season={1:1.1,2:1.0,3:1.0,4:0.95,5:0.95,6:0.9,7:0.8,8:0.7,9:1.05,10:1.15,11:1.2,12:1.1}
growth=lambda day:1+0.12*((day-START).days/365)
pw=[p["popularity"] for p in products]; cw=[c["weight"] for c in customers]
sales=[]; oid=1
day=START
while day<=END:
    if day.weekday()<5:
        n=int(random.gauss(28,5)*season[day.month]*growth(day))
        for _ in range(max(n,5)):
            c=random.choices(customers,cw)[0]
            lines=random.randint(1,5)
            order=oid; oid+=1
            for _ in range(lines):
                p=random.choices(products,pw)[0]
                big=c["customer_type"] in("Hospital",)
                qty=max(1,int(random.expovariate(1/(14 if big else 6))))
                disc=random.choice([0,0,0,0.03,0.05,0.08,0.12]) if not big else random.choice([0.05,0.08,0.12,0.15])
                price=round(p["list_price"]*(1-disc),2)
                sales.append(dict(order_id=f"SO-{order:06d}",order_date=day.isoformat(),branch_id=c["branch_id"],customer_id=c["customer_id"],
                    sales_rep=random.choice(reps[c["branch_id"]]),product_id=p["product_id"],quantity=qty,unit_price=price,
                    discount_pct=disc,unit_cost=p["unit_cost"],line_revenue=round(qty*price,2),line_cost=round(qty*p["unit_cost"],2)))
    day+=dt.timedelta(days=1)
w("fact_sales.csv",sales)

# monthly stock snapshots
months=[]; m=dt.date(2025,1,31)
while m<=END:
    months.append(m); nm=(m.replace(day=28)+dt.timedelta(days=4)).replace(day=1); m=(nm.replace(day=28)+dt.timedelta(days=4)).replace(day=1)-dt.timedelta(days=1)
sold={}
for s in sales: sold[(s["order_date"][:7],s["branch_id"],s["product_id"])]=sold.get((s["order_date"][:7],s["branch_id"],s["product_id"]),0)+s["quantity"]
snap=[]
for mo in months:
    for b in branches:
        for p in products:
            ym=mo.strftime("%Y-%m"); mv=sold.get((ym,b[0],p["product_id"]),0)
            base=p["reorder_level"]*random.uniform(0.2,2.6)
            if random.random()<0.06: base=random.uniform(0,p["reorder_level"]*0.4)       # near stock-out
            if p["popularity"]<1.15 and random.random()<0.35: base=p["reorder_level"]*random.uniform(3,6)  # slow movers overstocked
            snap.append(dict(snapshot_date=mo.isoformat(),branch_id=b[0],product_id=p["product_id"],units_on_hand=int(base),units_sold_month=mv,reorder_level=p["reorder_level"],stock_value=round(int(base)*p["unit_cost"],2)))
w("fact_stock_snapshot.csv",snap)

# data quality checks (RAG) - the kind of monitoring table that sells trust
checks=[("Sales: missing customer_id","fact_sales",0,"GREEN"),("Sales: negative quantity","fact_sales",0,"GREEN"),
 ("Sales: duplicate order lines","fact_sales",3,"AMBER"),("Stock: negative units_on_hand","fact_stock_snapshot",0,"GREEN"),
 ("Product: price below cost","dim_product",sum(1 for p in products if p["list_price"]<p["unit_cost"]*1.0),"GREEN"),
 ("Pipeline: ERP extract freshness (hours)","pipeline",7,"GREEN"),("Pipeline: CRM sync freshness (hours)","pipeline",31,"AMBER"),("Pipeline: accounting sync failures (7d)","pipeline",2,"RED")]
w("dq_checks.csv",[dict(check=c,table=t,issue_count=n,status=s,checked_at="2026-11-30") for c,t,n,s in checks])
print(len(sales),"sales lines;",len(snap),"stock rows;",len(products),"products;",len(customers),"customers")
