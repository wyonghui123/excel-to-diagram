import { describe, it, expect } from 'vitest'
import { mount } from '@vue/test-utils'

import StageIndicator from '../StageIndicator.vue'
import ActivityTimeline from '../ActivityTimeline.vue'

const globalConfig = {
  directives: { loading: () => {} },
  stubs: {
    'el-steps': {
      props: ['active', 'alignCenter', 'finishStatus'],
      template: '<div class="el-steps" :data-active="active"><slot /></div>',
    },
    'el-step': {
      props: ['title'],
      template: '<div class="el-step">{{ title }}</div>',
    },
    'el-empty': {
      props: ['description'],
      template: '<div class="el-empty">{{ description }}</div>',
    },
    'el-timeline': { template: '<div class="el-timeline"><slot /></div>' },
    'el-timeline-item': {
      props: ['timestamp', 'placement'],
      template: '<div class="el-timeline-item">{{ timestamp }}<slot /></div>',
    },
    'el-tag': { template: '<span class="el-tag"><slot /></span>' },
  },
}

describe('StageIndicator', () => {
  it('renders declared stages and marks current index', () => {
    const wrapper = mount(StageIndicator, {
      props: {
        stages: [
          { value: 'triage', label: '分诊' },
          { value: 'disposition', label: '处置' },
        ],
        current: 'disposition',
      },
      global: globalConfig,
    })
    expect(wrapper.findAll('.el-step').map((n) => n.text())).toEqual(['分诊', '处置'])
    expect(wrapper.find('.el-steps').attributes('data-active')).toBe('1')
  })

  it('falls back to the first step when current is unknown', () => {
    const wrapper = mount(StageIndicator, {
      props: { stages: [{ value: 'triage', label: '分诊' }], current: 'unknown' },
      global: globalConfig,
    })
    expect(wrapper.find('.el-steps').attributes('data-active')).toBe('0')
  })

  it('shows empty state without stages', () => {
    const wrapper = mount(StageIndicator, { props: { stages: [] }, global: globalConfig })
    expect(wrapper.find('.el-empty').text()).toBe('暂无阶段配置')
  })
})

describe('ActivityTimeline', () => {
  it('renders items with title, detail and actor', () => {
    const wrapper = mount(ActivityTimeline, {
      props: {
        items: [
          {
            at: '2026-11-19 11:00:00',
            actor: 'bob',
            source: 'task',
            title: '整改任务 completed',
            detail: 'ready → done',
            status: 'done',
          },
        ],
      },
      global: globalConfig,
    })
    expect(wrapper.findAll('.el-timeline-item')).toHaveLength(1)
    expect(wrapper.text()).toContain('整改任务 completed')
    expect(wrapper.text()).toContain('ready → done')
    expect(wrapper.text()).toContain('bob')
    expect(wrapper.find('.el-tag').text()).toBe('任务')
  })

  it('shows empty state when loaded without items', () => {
    const wrapper = mount(ActivityTimeline, {
      props: { items: [], loading: false },
      global: globalConfig,
    })
    expect(wrapper.find('.el-empty').text()).toBe('暂无活动')
  })

  it('hides empty state while loading', () => {
    const wrapper = mount(ActivityTimeline, {
      props: { items: [], loading: true },
      global: globalConfig,
    })
    expect(wrapper.find('.el-empty').exists()).toBe(false)
  })
})
