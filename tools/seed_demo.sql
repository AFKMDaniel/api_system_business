-- One PostgreSQL statement, executed inside the migration transaction.
DO $seed$
DECLARE
    team integer;
    other_team integer;
    manager integer := (SELECT id FROM users WHERE email='manager@example.com');
    worker integer := (SELECT id FROM users WHERE email='developer@example.com');
    reviewer integer := (SELECT id FROM users WHERE email='reviewer@example.com');
    stamp timestamptz := date_trunc('second', now());
BEGIN
    INSERT INTO teams(name,invite_code) VALUES ('Board demo 5000',gen_random_uuid()::text)
        RETURNING id INTO team;
    INSERT INTO team_members(team_id,user_id,role) VALUES
        (team,manager,'manager'),(team,worker,'employee'),(team,reviewer,'employee');

    INSERT INTO teams(name,invite_code) VALUES ('Isolation', gen_random_uuid()::text)
        RETURNING id INTO other_team;
    INSERT INTO team_members(team_id,user_id,role)
        SELECT other_team,id,'manager' FROM users WHERE email='outsider@example.com';
    INSERT INTO team_task_stages(team_id,name,stage_type,position,created_at) VALUES
        (other_team,'Open','OPEN',0,stamp),(other_team,'End','END',1,stamp);

    INSERT INTO team_task_stages(team_id,name,stage_type,position,created_at) VALUES
        (team,'Создано','OPEN',0,stamp - interval '100 days'),
        (team,'В работе','MIDDLE',1,stamp - interval '100 days'),
        (team,'Проверка','MIDDLE',2,stamp - interval '100 days'),
        (team,'Тестирование','MIDDLE',3,stamp - interval '100 days'),
        (team,'Ожидание','MIDDLE',4,stamp - interval '100 days'),
        (team,'Закрыто','END',5,stamp - interval '100 days');
    INSERT INTO team_stage_transitions(team_id,from_stage_id,to_stage_id,requires_privilege)
    SELECT team,a.id,b.id,5 IN (a.position,b.position)
    FROM team_task_stages a JOIN team_task_stages b ON b.team_id=a.team_id
    WHERE a.team_id=team AND (abs(a.position-b.position)=1 OR (a.position,b.position) IN ((0,2),(4,1)));

    WITH items AS (
        SELECT n, CASE WHEN n<=1250 THEN 1 WHEN n<=3200 THEN 2
                       WHEN n<=3207 THEN 3 WHEN n<=3217 THEN 4 ELSE 6 END AS pos,
               CASE WHEN n%2=0 THEN worker ELSE reviewer END AS owner_id,
               stamp - ((n*37)%360)*interval '1 hour' AS changed,
               (ARRAY['API','Frontend','PostgreSQL','Redis','Документация','Интеграции'])[1+n%6] AS area,
               (ARRAY['Проверить фильтры','Исправить валидацию','Дополнить тесты',
                      'Обновить схему','Сверить права доступа'])[1+n%5] AS action
        FROM generate_series(1,5000) AS g(n)
    )
    INSERT INTO tasks(team_id,stage_id,title,description,executor_user_id,last_executor_user_id,
                      grade,created_at,change_stage_at,deadline,close_date)
    SELECT team,s.id,format('%s · %s #%s',area,action,n),
           format('Проверить сценарий %s в модуле «%s» и приложить результат к задаче.',n,area),
           CASE WHEN pos BETWEEN 2 AND 5 OR (pos=1 AND n%3=0) THEN owner_id END,
           CASE WHEN pos=6 THEN owner_id END,
           CASE WHEN pos=6 THEN 1+n%5 END,
           CASE WHEN pos=1 THEN changed ELSE changed-interval '20 days' END,
           changed,changed+(1+n%30)*interval '1 day',CASE WHEN pos=6 THEN changed END
    FROM items JOIN team_task_stages s ON s.team_id=team AND s.position=pos-1 ORDER BY n;

    INSERT INTO task_comments(task_id,user_id,text,created_at)
    SELECT t.id,manager,format('Уточнение %s. Проверьте критерии приёмки.',i),t.created_at+i*interval '1 hour'
    FROM tasks t JOIN team_task_stages s ON s.id=t.stage_id CROSS JOIN generate_series(1,2) i
    WHERE t.team_id=team AND s.position=1;

    INSERT INTO task_workflow_notes(task_id,user_id,kind,text,created_at)
    SELECT id,worker,'latest_comment',format('Проверка %s. Ожидаю подтверждение от команды.',i),
           created_at+i*interval '1 day'
    FROM (SELECT id,created_at FROM tasks WHERE team_id=team AND executor_user_id=worker
          ORDER BY created_at,id LIMIT 100) t CROSS JOIN generate_series(1,5) i;

    INSERT INTO activity(team_id,author_id,task_id,recipient_id,action,details,created_at)
    SELECT team,manager,id,executor_user_id,'task.created',jsonb_build_object('stage_id',stage_id),created_at FROM tasks WHERE team_id=team;

    INSERT INTO meetings(team_id,creator_id,title,description,start_time,end_time,created_at)
    SELECT team,manager,'Синхронизация #'||i,'Сверка задач',
           stamp+i*interval '1 day', stamp+i*interval '1 day'+interval '30 min', stamp
    FROM generate_series(-7,21) i;
    INSERT INTO meeting_participants(meeting_id,user_id)
    SELECT id,worker FROM meetings WHERE team_id=team;
    INSERT INTO task_attachments(task_id,user_id,name,content)
    SELECT id,manager,'demo-'||id||'.txt',convert_to(title,'UTF8')
    FROM tasks WHERE team_id=team ORDER BY id LIMIT 30;

    INSERT INTO task_workflow_notes(task_id,user_id,kind,text,created_at)
    SELECT id,manager,'return_reason','Уточнить требования #'||id,change_stage_at
    FROM tasks WHERE team_id=team AND executor_user_id IS NOT NULL ORDER BY id LIMIT 50;

    INSERT INTO task_stage_events(task_id,payload)
    SELECT t.id,jsonb_build_object(
        'from_stage_id',a.id,'to_stage_id',b.id,'user_id',manager,'changed_at',t.change_stage_at,
        'from_stage',jsonb_build_object('id',a.id,'position',0,'type','OPEN','name',a.name),
        'to_stage',jsonb_build_object('id',b.id,'position',1,'type','MIDDLE','name',b.name))
    FROM tasks t JOIN team_task_stages b ON t.stage_id=b.id
    JOIN team_task_stages a ON a.team_id=t.team_id AND a.position=0
    WHERE t.team_id=team AND b.position=1;
END;
$seed$;
