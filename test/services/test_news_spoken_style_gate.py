from app.services.news_spoken_review import _spoken_issues as issues

source={'text':'社交媒体上有人质疑餐厅后方机器是否合法，警方因此展开调查。房产所有者称对方租下了场地。','_kpos_script_style':'standard'}
old='21日，警方搜查餐厅，在后院穿过树洞，经过养蛙塘。房产所有者称自己没有参与。警方下令拘留涉案人员。'
new='芭提雅警方在餐厅查获老虎机。此前网上有人质疑机器是否合法。房东说自己只出租场地。调查人员正在追查租客。'
def test_regression_flags_the_actual_structural_and_wording_problems():
    found=issues(old,source)
    assert len(found)==4
    assert any('调查起点' in x for x in found)
def test_corrected_chain_and_natural_roles_pass():assert not issues(new,source)
def test_missing_source_cause_must_not_be_invented():assert not issues('警方在芭提雅查获老虎机，正在追查租客。',{'text':'警方查获老虎机，正在追查租客。'})
def test_non_rental_owner_is_not_relabelled_landlord():assert not issues('房产所有者申请产权登记。',{'text':'房产所有者申请产权登记。'})
def test_scene_style_does_not_inherit_standard_chain_order():assert not issues('21日，警方穿过树洞发现密室。',{'text':source['text'],'_kpos_script_style':'scene'})
def test_full_month_date_action_sentence_not_flagged():assert not issues('11月21日，警方根据网上线索搜查餐厅。',source)
