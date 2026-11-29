package com.anynote.note.service.impl;

import com.anynote.note.api.model.po.UserKnowledgeBase;
import com.anynote.note.mapper.UserKnowledgeBaseMapper;
import com.anynote.note.model.bo.UserKnowledgeBaseParam;
import com.baomidou.mybatisplus.core.MybatisConfiguration;
import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.baomidou.mybatisplus.core.metadata.TableInfoHelper;
import org.apache.ibatis.builder.MapperBuilderAssistant;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.ArgumentCaptor;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.test.util.ReflectionTestUtils;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

/**
 * 用户知识库成员关系的单元测试。
 *
 * @author 称霸幼儿园
 */
@ExtendWith(MockitoExtension.class)
class UserKnowledgeBaseServiceImplTest {

    @Mock
    private UserKnowledgeBaseMapper userKnowledgeBaseMapper;

    private UserKnowledgeBaseServiceImpl service;

    @BeforeAll
    static void initTableInfo() {
        if (TableInfoHelper.getTableInfo(UserKnowledgeBase.class) == null) {
            TableInfoHelper.initTableInfo(
                    new MapperBuilderAssistant(new MybatisConfiguration(), ""), UserKnowledgeBase.class);
        }
    }

    @BeforeEach
    void setUp() {
        service = new UserKnowledgeBaseServiceImpl();
        ReflectionTestUtils.setField(service, "baseMapper", userKnowledgeBaseMapper);
    }

    /**
     * 移除成员时只删除指定知识库中的成员关系。
     */
    @Test
    void deleteUserKnowledgeBaseOnlyDeletesSpecifiedMembership() {
        when(userKnowledgeBaseMapper.delete(any())).thenReturn(1);

        service.deleteUserKnowledgeBase(UserKnowledgeBaseParam.UserKnowledgeBaseParamBuilder()
                .userId(7L)
                .knowledgeBaseId(3L)
                .build());

        ArgumentCaptor<LambdaQueryWrapper<UserKnowledgeBase>> captor =
                ArgumentCaptor.forClass(LambdaQueryWrapper.class);
        verify(userKnowledgeBaseMapper).delete(captor.capture());
        LambdaQueryWrapper<UserKnowledgeBase> wrapper = captor.getValue();
        assertThat(wrapper.getSqlSegment()).contains("user_id").contains("knowledge_base_id");
        assertThat(wrapper.getParamNameValuePairs().values()).containsExactlyInAnyOrder(7L, 3L);
    }
}
