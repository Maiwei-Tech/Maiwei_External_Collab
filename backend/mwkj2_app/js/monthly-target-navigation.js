/* Monthly target links use the portal's hash routes and explicit BI context. */
(function () {
    'use strict';
    const version='20261105-performance-reward';
    const validMonth=value=>/^\d{4}-(0[1-9]|1[0-2])$/.test(value || '');
    function monthRange(value) {
        if(!validMonth(value))return null;
        const end=new Date(value+'-01T00:00:00');end.setMonth(end.getMonth()+1,0);
        return {start:value+'-01',end:value+'-'+String(end.getDate()).padStart(2,'0')};
    }
    function backHref({management,who,month,group}) {
        const route=management?'/amz/person':'/amz/merchandising';
        const query=new URLSearchParams({from:'monthly-targets',v:version});
        query.set(management?'leader':'operator',who || 'all');
        if(validMonth(month))query.set('month',month);
        if(['all','ph','jp'].includes(group))query.set('group_type',group);
        return '/#'+route+'?'+query;
    }
    function returnContext(search) {
        const params=new URLSearchParams(search);
        if(params.get('from')!=='monthly-targets')return null;
        return {operator:params.get('operator') || '',leader:params.get('leader') || '',
            month:validMonth(params.get('month'))?params.get('month'):'',
            group:['all','ph','jp'].includes(params.get('group_type'))?params.get('group_type'):''};
    }
    window.MonthlyTargetNavigation={validMonth,monthRange,backHref,returnContext};
})();
