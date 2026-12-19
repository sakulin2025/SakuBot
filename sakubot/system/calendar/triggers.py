"""Events are documented dictionaries, with no mandatory payload typing layer."""
from sakubot.plugin import object_schema,text


def register(plugin):
    obj=object_schema({'id':text('稳定对象ID'),'kind':text('calendar/schedule/record/subscription'),'calendar_id':text('所属日历ID'),'subscription_id':text('来源订阅ID，无则空'),'source_key':text('来源稳定键，无则空'),'data':{'type':'object','additionalProperties':True,'description':'对象正文，详见日历插件文档'},'version':{'type':'integer','description':'对象版本'},'updated':{'type':'number','description':'更新时间Unix秒'}})
    instance=object_schema({'id':text('schedule_id@YYYY-MM-DD'),'schedule_id':text('所属系列ID'),'calendar_id':text('日历ID'),'subscription_id':text('来源订阅ID'),'title':text('标题'),'category':text('分类'),'start':text('含时区开始时间'),'end':text('含时区结束时间'),'all_day':{'type':'boolean','description':'是否全天'},'data':{'type':'object','description':'日程正文，含重复与提醒设置','additionalProperties':True},'version':{'type':'integer','description':'系列版本'}})
    for family in ('object.created','object.updated','object.deleted','schedule.created','schedule.updated','schedule.cancelled'):
        plugin.trigger_source(family+'.*.*','日历 '+family,event_schema=object_schema({'object':obj}),id_description='calendar.'+family+'.<calendar_id>.<object_id>；支持任意层级通配符')
    for family,title in [('starting','日程提前提醒'),('started','日程开始'),('ended','日程结束')]:
        plugin.trigger_source('occurrence.'+family+'.*.*',title,event_schema=object_schema({'occurrence':instance,'due_at':{'type':'number','description':'本次触发的计划时间Unix秒'},'reminder_minutes':{'type':['integer','null'],'description':'starting为提前分钟，其他为null'}}),id_description='calendar.occurrence.'+family+'.<calendar_id>.<schedule_id>，例如calendar.occurrence.started.personal.*；最多补触发停机前15分钟内的边界')
    plugin.trigger_source('subscription.updated.*','日历订阅更新',event_schema=object_schema({'subscription_id':text('订阅ID'),'count':{'type':'integer','description':'本次来源条目数'}}),id_description='calendar.subscription.updated.<subscription_id>')
    plugin.trigger_source('subscription.failed.*','日历订阅更新失败',event_schema=object_schema({'subscription_id':text('订阅ID'),'error':text('错误类型')}),id_description='calendar.subscription.failed.<subscription_id>')
    plugin.trigger_source('data.changed','日历附加资料变化',event_schema=object_schema({k:text(v) for k,v in {'ref':'资料所属元素','namespace':'命名空间','key':'资料键','action':'set/merge/delete'}.items()}))
