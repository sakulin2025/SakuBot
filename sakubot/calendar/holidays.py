"""Versioned official annual arrangements, separate from statutory dates."""
from datetime import date,timedelta

SOURCES={2026:'https://www.beijing.gov.cn/zhengce/zhengcefagui/202511/t20251104_4258873.html',2027:'https://www1.xinhuanet.com/politics/20261105/f90cd6ad4df94ab4833b141e52ccfc13/c.html'}
ARRANGEMENTS={
2026:[('元旦','01-01','01-03',['01-04'],['01-01']),('春节','02-15','02-23',['02-14','02-28'],['02-16','02-17','02-18','02-19']),('清明节','04-04','04-06',[],['04-05']),('劳动节','05-01','05-05',['05-09'],['05-01','05-02']),('端午节','06-19','06-21',[],['06-19']),('中秋节','09-25','09-27',[],['09-25']),('国庆节','10-01','10-07',['09-20','10-10'],['10-01','10-02','10-03'])],
2027:[('元旦','01-01','01-03',[],['01-01']),('春节','02-05','02-13',['01-31','02-14'],['02-05','02-06','02-07','02-08']),('清明节','04-03','04-05',[],['04-05']),('劳动节','05-01','05-05',['05-08'],['05-01','05-02']),('端午节','06-09','06-09',[],['06-09']),('中秋节','09-15','09-15',[],['09-15']),('国庆节','10-01','10-07',['09-26','10-09'],['10-01','10-02','10-03'])]}


def day_info(day):
    day=date.fromisoformat(day) if isinstance(day,str) else day
    result={'date':day.isoformat(),'known':day.year in ARRANGEMENTS,'weekend':day.weekday()>=5,
            'holiday':False,'statutory':False,'makeup_work':False,'name':'','source':SOURCES.get(day.year)}
    for name,first,last,work,statutory in ARRANGEMENTS.get(day.year,[]):
        prefix=str(day.year)+'-'
        if prefix+first<=day.isoformat()<=prefix+last:result.update(holiday=True,name=name)
        if day.strftime('%m-%d') in statutory:result['statutory']=True
        if day.strftime('%m-%d') in work:result.update(makeup_work=True,name=name+'补班')
    result['adjusted_rest']=result['holiday'] and not result['statutory']
    result['workday']=result['makeup_work'] or not(result['weekend'] or result['holiday']) if result['known'] else None
    return result


def generate(subscription,begin,end):
    items=[]
    categories=subscription['data'].get('params',{}).get('categories',['holiday','makeup_work'])
    for year in ARRANGEMENTS:
        day=date(year,1,1)
        while day.year==year:
            info=day_info(day)
            for category in categories:
                if category not in ('holiday','statutory','adjusted_rest','makeup_work','weekend'):raise ValueError('未知节假日分类')
                if info[category]:
                    items.append({'source_key':category+':'+day.isoformat(),'data':{'title':info['name'] or '周末','start':day.isoformat(),'end':(day+timedelta(days=1)).isoformat(),'all_day':True,'timezone':'Asia/Shanghai','category':category,'holiday':info,'reminders':[]}})
            day+=timedelta(days=1)
    return {'items':items,'coverage_start':'2026-01-01','coverage_end':'2027-12-31','source':SOURCES,'version':'official-2026-2027-20261117'}
