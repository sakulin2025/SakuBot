"""Mattermost thread semantics; framework only carries opaque per-run reply context."""
from datetime import datetime
from zoneinfo import ZoneInfo

from sakubot.prompt_text import fields, line

from .tools import identifier


class Threads:
    def reply_context_prompt(self, context):
        if context.get('root_id'):
            return ('当前回复位置是 Mattermost 话题。自动回复和未指定 thread_id 的 mattermost_send 会跟随当前话题。'
                    '可用 wake_event_info 查询根消息 ID，将 thread_id 设为空字符串可单次发送到频道主消息流。')
        return '当前回复位置是 Mattermost 频道主消息流。' if context.get('kind') == 'mattermost_channel' else ''

    @staticmethod
    def root_message_details(root):
        if not root or not root.get('available'):
            return '话题根消息暂时无法读取。'

        sender = root['sender']
        created = root.get('create_at')
        when = ''
        if type(created) in (int, float) and created > 0:
            try:
                when = datetime.fromtimestamp(created / 1000, ZoneInfo('Asia/Shanghai')).strftime('%Y-%m-%d %H:%M:%S（北京时间）')
            except (OverflowError, OSError, ValueError):
                pass
        author = line(sender.get('display_name') or sender.get('username') or '')[:120]
        heading = '话题根消息（历史引用）'
        if author or when:
            heading += ' · ' + ' · '.join(filter(None, [author, when]))
        content = fields([(heading, root.get('message') or '无文字正文')])
        if root.get('truncated'):
            content += '\n  正文已截取，完整内容可按根消息查询。'
        if root.get('file_count'):
            content += f"\n  原消息包含 {root['file_count']} 个附件。"
        return content

    async def incoming_reply_context(self,post,current_sender=None):
        root=post.get('root_id') or ''
        if root:identifier(root,'话题根消息ID')
        context={'kind':'mattermost_thread' if root else 'mattermost_channel',
            'channel_id':post['channel_id'],'root_id':root,'post_id':post['id']}
        if not root:return context
        try:
            original=await self.request_json('GET','api/v4/posts/'+root,truncate=False)
            if not isinstance(original,dict) or original.get('id')!=root or original.get('channel_id')!=post['channel_id'] or original.get('delete_at'):
                raise ValueError('根消息不存在或频道不匹配')
            author=identifier(original.get('user_id',''),'根消息发送者ID')
            user={}
            if current_sender and author==post['user_id']:
                user=current_sender
            else:
                try:
                    profile=await self.request_json('GET','api/v4/users/'+author,truncate=False)
                    user={'username':profile.get('username',''),'display_name':' '.join(filter(None,[profile.get('first_name'),profile.get('last_name')]))}
                except Exception:
                    pass  # Stable user ID remains authoritative even if profile lookup fails.
            message=str(original.get('message') or '')
            files=[value for value in (original.get('file_ids') or []) if isinstance(value,str)]
            context['root_message']={'available':True,'id':root,'channel_id':post['channel_id'],
                'sender':{'id':author,'username':user.get('username',''),'display_name':user.get('display_name','')},
                'create_at':original.get('create_at'),'update_at':original.get('update_at'),
                'message':message[:12000],'truncated':len(message)>12000,
                'file_ids':files[:5],'file_count':len(files)}
        except Exception as exc:
            context['root_message']={'available':False,'id':root}
            self.runtime.store.log('warning',self.id,'mattermost.thread.root_unavailable',
                data={'post_id':post['id'],'root_id':root,'error':type(exc).__name__})
        return context

    def thread_resolver(self,packet,channel):
        def resolve():
            callback=packet.get('_reply_context_resolver')
            context=callback() if callback else packet.get('reply_context',{})
            if not isinstance(context,dict) or context.get('channel_id')!=channel:return ''
            return context.get('root_id','')
        return resolve

    async def selected_thread(self,inv,args,channel):
        explicit='thread_id' in args or 'root_id' in args
        if 'thread_id' in args and 'root_id' in args and args['thread_id']!=args['root_id']:
            raise ValueError('thread_id与root_id不一致，请只指定一个话题')
        if not explicit:
            from sakubot.reply_location import resolve
            key=self.id+'.'+self.source_id(channel)
            context=resolve(inv.metadata.get('_reply_location'),key)
            return context.get('root_id','') if context.get('channel_id')==channel else ''
        value=args.get('thread_id',args.get('root_id',''))
        if not value:return ''
        post=await self.request_json('GET','api/v4/posts/'+identifier(value,'话题消息ID'),truncate=False)
        if not isinstance(post,dict) or post.get('channel_id')!=channel:
            raise ValueError('所选话题不属于目标频道')
        root=post.get('root_id') or post.get('id')
        return identifier(root,'话题根消息ID')
